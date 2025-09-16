from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Literal
from elasticsearch import Elasticsearch
from datetime import datetime
import json
import logging
from contextlib import asynccontextmanager
from models import RawPost, SearchResponse, AnalyticsResponse
from esm import ElasticsearchManager
# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize Elasticsearch manager
es_manager = ElasticsearchManager()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await es_manager.initialize()
    yield
    # Shutdown (if needed)

# Initialize FastAPI app
app = FastAPI(
    title="Social Media Posts API",
    description="API for managing and searching social media posts using Elasticsearch",
    version="1.0.0",
    lifespan=lifespan
)

@app.get("/")
async def root():
    """Health check endpoint"""
    return {"message": "Social Media Posts API is running", "status": "healthy"}

@app.post("/posts/", response_model=Dict[str, str])
async def insert_post(raw_post: RawPost):
    """Insert a post preserving original JSON structure"""
    success = es_manager.insert_raw_post(raw_post.provider, raw_post.data)
    if success:
        return {"message": "Post inserted successfully with original structure preserved"}
    else:
        raise HTTPException(status_code=500, detail="Failed to insert post")

@app.post("/posts/bulk/", response_model=Dict[str, Any])
async def insert_posts_bulk(posts: List[RawPost]):
    """Insert multiple posts preserving their original JSON structures"""
    successful = 0
    failed = 0
    errors = []
    
    for i, raw_post in enumerate(posts):
        try:
            if es_manager.insert_raw_post(raw_post.provider, raw_post.data):
                successful += 1
            else:
                failed += 1
                errors.append(f"Post {i}: Failed to insert into Elasticsearch")
        except Exception as e:
            failed += 1
            errors.append(f"Post {i}: {str(e)}")
    
    return {
        "message": "Bulk insert completed - original structures preserved",
        "successful": successful,
        "failed": failed,
        "total": len(posts),
        "errors": errors[:10]  # Limit error messages
    }

@app.get("/posts/search/", response_model=SearchResponse)
async def search_posts(
    keyword: str = Query(..., description="Search keyword"),
    is_profile_search: bool = Query(False, description="Search only in profiles/usernames"),
    provider: Optional[str] = Query(None, description="Filter by provider (twitter, instagram, reddit)"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of results")
):
    """Search posts by keyword with optional filters"""
    result = es_manager.search_posts(keyword, is_profile_search, provider, limit)
    
    return SearchResponse(
        total=result["total"],
        posts=result["posts"],
        took=result["took"],
        profiles=result.get("profiles")
    )

@app.get("/analytics/", response_model=AnalyticsResponse)
async def get_analytics():
    """Get comprehensive analytics about stored posts"""
    analytics = es_manager.get_analytics()
    
    return AnalyticsResponse(
        total_posts=analytics["total_posts"],
        posts_by_provider=analytics["posts_by_provider"],
        top_users=analytics["top_users"],
        posts_by_date=analytics["posts_by_date"],
        note=analytics["note"]
    )

@app.get("/posts/by-provider/{provider}")
async def get_posts_by_provider(
    provider: str,
    limit: int = Query(50, ge=1, le=500)
):
    """Get posts by specific provider - returns original JSON structures"""
    result = es_manager.search_posts("*", provider=provider, limit=limit)
    return {
        "provider": provider,
        "total": result["total"],
        "posts": result["posts"]  # Original structures preserved
    }

@app.delete("/posts/{provider}/{post_id}")
async def delete_post(provider: str, post_id: str):
    """Delete a specific post by provider and post ID"""
    try:
        # Search for the specific post by provider and post_id
        search_body = {
            "query": {
                "bool": {
                    "must": [
                        {"term": {"provider": provider}},
                        {"term": {"post_id": post_id}}
                    ]
                }
            },
            "size": 1
        }
        
        response = es_manager.client.search(index=es_manager.index_name, body=search_body)
        
        if response['hits']['total']['value'] == 0:
            raise HTTPException(status_code=404, detail=f"Post with ID {post_id} not found for provider {provider}")
        
        # Delete the found post
        hit = response['hits']['hits'][0]
        delete_response = es_manager.client.delete(
            index=es_manager.index_name, 
            id=hit['_id']
        )
        
        if delete_response['result'] == 'deleted':
            return {"message": f"Post {post_id} from {provider} deleted successfully"}
        else:
            raise HTTPException(status_code=500, detail="Failed to delete post")
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting post: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete post")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)