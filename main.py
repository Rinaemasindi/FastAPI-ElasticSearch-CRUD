from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Literal
from elasticsearch import Elasticsearch
from datetime import datetime
import json
import logging
from contextlib import asynccontextmanager
from models import PostData, SearchResponse, AnalyticsResponse
from esm import ElasticsearchManager
# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize Elasticsearch manager
es_manager = ElasticsearchManager("127.0.0.1",9200)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    try:
        print("Initializing Elasticsearch")
        test = await es_manager.initialize()
        print("Elasticsearch initialized successfully"+ str(test))
        logger.info("Elasticsearch initialized successfully")
    except Exception as e:
        logger.error(f"Failed to initialize Elasticsearch: {e}")
        logger.error("Please ensure Elasticsearch is running at http://127.0.0.1:9200")
        raise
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
async def insert_post(post_data: PostData):
    """Insert a post preserving original JSON structure"""
    success = es_manager.insert_raw_post(post_data.info, post_data.data)
    if success:
        return {"message": "Post inserted successfully with original structure preserved"}
    else:
        raise HTTPException(status_code=500, detail="Failed to insert post")

@app.get("/posts/search/", response_model=SearchResponse)
async def search_posts(
    keyword: Optional[str] = Query(None, description="Search keyword (optional)"),
    is_profile_search: bool = Query(False, description="Search only in profiles/usernames"),
    provider: Optional[str] = Query(None, description="Filter by provider (twitter, instagram, reddit)"),
    post_id: Optional[str] = Query(None, description="Search by specific post ID"),
    limit: Optional[int] = Query(None, ge=1, description="Maximum number of results (no limit if not specified)"),
    start_date: Optional[str] = Query(None, description="Start date filter (YYYY-MM-DD format)"),
    end_date: Optional[str] = Query(None, description="End date filter (YYYY-MM-DD format)")
):
    """Search posts by keyword with optional filters"""
    result = es_manager.search_posts(keyword, is_profile_search, provider, post_id, limit, start_date, end_date)
    
    return SearchResponse(
        total=result["total"],
        posts=result["posts"],
        took=result["took"],
        returned=result["returned"],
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

@app.get("/posts/all/", response_model=SearchResponse)
async def get_all_posts(
    limit: Optional[int] = Query(None, ge=1, description="Maximum number of results (no limit if not specified)"),
    provider: Optional[str] = Query(None, description="Filter by provider (twitter, instagram, reddit)"),
    start_date: Optional[str] = Query(None, description="Start date filter (YYYY-MM-DD format)"),
    end_date: Optional[str] = Query(None, description="End date filter (YYYY-MM-DD format)")
):
    """Get all posts with optional filters - returns original JSON structures"""
    result = es_manager.search_posts("*", False, provider, None, limit, start_date, end_date)
    return SearchResponse(
        total=result["total"],
        posts=result["posts"],
        took=result["took"],
        returned=result["returned"]
    )

@app.get("/posts/by-id/{post_id}")
async def get_post_by_id(
    post_id: str,
    provider: Optional[str] = Query(None, description="Filter by provider for faster search")
):
    """Get a specific post by its ID"""
    result = es_manager.search_posts(None, False, provider, post_id, 1, None, None)
    
    if result["total"] == 0:
        raise HTTPException(status_code=404, detail=f"Post with ID {post_id} not found")
    
    return {
        "post_id": post_id,
        "total": result["total"],
        "post": result["posts"][0] if result["posts"] else None
    }

@app.get("/posts/by-provider/{provider}")
async def get_posts_by_provider(
    provider: str,
    limit: Optional[int] = Query(None, ge=1, description="Maximum number of results (no limit if not specified)"),
    start_date: Optional[str] = Query(None, description="Start date filter (YYYY-MM-DD format)"),
    end_date: Optional[str] = Query(None, description="End date filter (YYYY-MM-DD format)")
):
    """Get posts by specific provider - returns original JSON structures"""
    result = es_manager.search_posts("*", False, provider, None, limit, start_date, end_date)
    return {
        "provider": provider,
        "total": result["total"],
        "returned": result["returned"],
        "posts": result["posts"]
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

