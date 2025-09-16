from typing import Optional, Dict, Any
from elasticsearch import Elasticsearch
from datetime import datetime
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ElasticsearchManager:
    def __init__(self, host="localhost", port=9200):
        self.client = Elasticsearch([f"http://{host}:{port}"])
        self.index_name = "social_media_posts"
        
    def extract_searchable_fields(self, data: Dict[str, Any], provider: str) -> Dict[str, Any]:
        """Extract key fields for search without changing original structure"""
        searchable = {
            "provider": provider,
            "original_data": data,  # Store complete original JSON
            "searchable_text": "",
            "username": "",
            "post_id": "",
            "created_at": datetime.now().isoformat()
        }
        
        if provider.lower() == "twitter":
            searchable.update(self._extract_twitter_fields(data))
        elif provider.lower() == "instagram":
            searchable.update(self._extract_instagram_fields(data))
        elif provider.lower() == "reddit":
            searchable.update(self._extract_reddit_fields(data))
        else:
            searchable.update(self._extract_generic_fields(data))
            
        return searchable
    
    def _extract_twitter_fields(self, data: Dict[str, Any]) -> Dict[str, str]:
        """Extract searchable fields from Twitter data without modifying structure"""
        # Handle Twitter API v2
        if "data" in data and isinstance(data["data"], dict):
            tweet = data["data"]
            author = data.get("includes", {}).get("users", [{}])[0]
            username = author.get("username", "")
            text = tweet.get("text", "")
            post_id = tweet.get("id", "")
            created_at = tweet.get("created_at", "")
        # Handle Twitter API v1.1
        else:
            username = data.get("user", {}).get("screen_name", data.get("screen_name", ""))
            text = data.get("full_text", data.get("text", ""))
            post_id = data.get("id_str", str(data.get("id", "")))
            created_at = data.get("created_at", "")
        
        # Combine all searchable text
        searchable_text = f"{text} {username}".strip()
        
        return {
            "searchable_text": searchable_text,
            "username": username,
            "post_id": post_id,
            "created_at": created_at or datetime.now().isoformat()
        }
    
    def _extract_instagram_fields(self, data: Dict[str, Any]) -> Dict[str, str]:
        """Extract searchable fields from Instagram data"""
        username = data.get("username", data.get("user", {}).get("username", ""))
        caption = data.get("caption", data.get("text", ""))
        post_id = data.get("id", "")
        created_at = data.get("timestamp", data.get("created_time", ""))
        
        searchable_text = f"{caption} {username}".strip()
        
        return {
            "searchable_text": searchable_text,
            "username": username,
            "post_id": post_id,
            "created_at": created_at or datetime.now().isoformat()
        }
    
    def _extract_reddit_fields(self, data: Dict[str, Any]) -> Dict[str, str]:
        """Extract searchable fields from Reddit data"""
        if "data" in data:
            post_data = data["data"]
        else:
            post_data = data
            
        username = post_data.get("author", "")
        title = post_data.get("title", "")
        selftext = post_data.get("selftext", "")
        post_id = post_data.get("id", "")
        created_utc = post_data.get("created_utc", "")
        
        # Combine title and content for search
        searchable_text = f"{title} {selftext} {username}".strip()
        
        # Convert timestamp if needed
        if created_utc and isinstance(created_utc, (int, float)):
            created_at = datetime.fromtimestamp(created_utc).isoformat()
        else:
            created_at = datetime.now().isoformat()
        
        return {
            "searchable_text": searchable_text,
            "username": username,
            "post_id": post_id,
            "created_at": created_at
        }
    
    def _extract_generic_fields(self, data: Dict[str, Any]) -> Dict[str, str]:
        """Extract searchable fields from unknown format"""
        # Try common field variations
        username = (data.get("username") or data.get("user", {}).get("name") or 
                   data.get("author") or data.get("screen_name") or "")
        
        content = (data.get("content") or data.get("text") or data.get("message") or 
                  data.get("body") or data.get("caption") or data.get("title") or "")
        
        post_id = str(data.get("id") or data.get("post_id") or data.get("id_str") or "")
        
        searchable_text = f"{content} {username}".strip()
        
        return {
            "searchable_text": searchable_text,
            "username": username,
            "post_id": post_id,
            "created_at": datetime.now().isoformat()
        }
        
    async def initialize(self):
        """Initialize Elasticsearch index with proper mappings for original structures"""
        if not self.client.indices.exists(index=self.index_name):
            mapping = {
                "mappings": {
                    "properties": {
                        "provider": {"type": "keyword"},
                        "original_data": {"type": "object", "enabled": False},  # Store as-is, no indexing
                        "searchable_text": {"type": "text", "analyzer": "standard"},
                        "username": {
                            "type": "text",
                            "analyzer": "standard", 
                            "fields": {"keyword": {"type": "keyword"}}
                        },
                        "post_id": {"type": "keyword"},
                        "created_at": {"type": "date"}
                    }
                },
                "settings": {
                    "number_of_shards": 1,
                    "number_of_replicas": 0
                }
            }
            self.client.indices.create(index=self.index_name, body=mapping)
            logger.info(f"Created index: {self.index_name}")
        else:
            logger.info(f"Index {self.index_name} already exists")

    def insert_raw_post(self, provider: str, data: Dict[str, Any]) -> bool:
        """Insert a post preserving original JSON structure"""
        try:
            # Extract minimal searchable fields but keep original structure
            searchable_doc = self.extract_searchable_fields(data, provider)
            
            response = self.client.index(
                index=self.index_name,
                id=f"{provider}_{searchable_doc['post_id']}_{hash(str(data))}",
                body=searchable_doc
            )
            return response['result'] in ['created', 'updated']
        except Exception as e:
            logger.error(f"Error inserting raw post: {e}")
            return False

    def search_posts(self, keyword: str, is_profile_search: bool = False, 
                    provider: Optional[str] = None, limit: int = 100) -> Dict[str, Any]:
        """Search posts by keyword, returning original JSON structures"""
        try:
            if is_profile_search:
                # Search only in usernames
                query = {
                    "bool": {
                        "must": [
                            {
                                "match": {
                                    "username": {
                                        "query": keyword,
                                        "fuzziness": "AUTO"
                                    }
                                }
                            }
                        ]
                    }
                }
            else:
                # Search in all searchable text
                query = {
                    "bool": {
                        "must": [
                            {
                                "multi_match": {
                                    "query": keyword,
                                    "fields": ["searchable_text^2", "username^1.5"],
                                    "fuzziness": "AUTO"
                                }
                            }
                        ]
                    }
                }

            # Add provider filter if specified
            if provider:
                query["bool"]["filter"] = [{"term": {"provider": provider}}]

            search_body = {
                "query": query,
                "size": limit,
                "sort": [{"created_at": {"order": "desc"}}]
            }

            response = self.client.search(index=self.index_name, body=search_body)
            
            posts = []
            profiles = set()
            
            for hit in response['hits']['hits']:
                # Return the original_data (preserving original structure)
                original_post = hit['_source']['original_data']
                posts.append(original_post)
                profiles.add(hit['_source']['username'])

            result = {
                "total": response['hits']['total']['value'],
                "posts": posts,  # Original JSON structures preserved
                "took": response['took']
            }

            if is_profile_search:
                result["profiles"] = list(profiles)

            return result

        except Exception as e:
            logger.error(f"Error searching posts: {e}")
            return {"total": 0, "posts": [], "took": 0}

    def get_analytics(self) -> Dict[str, Any]:
        """Get comprehensive analytics about stored posts using original data"""
        try:
            # Total posts count
            total_response = self.client.count(index=self.index_name)
            total_posts = total_response['count']

            # Posts by provider
            provider_agg = self.client.search(
                index=self.index_name,
                body={
                    "size": 0,
                    "aggs": {
                        "providers": {
                            "terms": {"field": "provider", "size": 10}
                        }
                    }
                }
            )

            # Top users by post count
            users_agg = self.client.search(
                index=self.index_name,
                body={
                    "size": 0,
                    "aggs": {
                        "users": {
                            "terms": {"field": "username.keyword", "size": 20}
                        }
                    }
                }
            )

            # Posts by date
            date_agg = self.client.search(
                index=self.index_name,
                body={
                    "size": 0,
                    "aggs": {
                        "posts_by_date": {
                            "date_histogram": {
                                "field": "created_at",
                                "calendar_interval": "day"
                            }
                        }
                    }
                }
            )

            # Format results
            posts_by_provider = {}
            for bucket in provider_agg['aggregations']['providers']['buckets']:
                posts_by_provider[bucket['key']] = bucket['doc_count']

            top_users = []
            for bucket in users_agg['aggregations']['users']['buckets']:
                top_users.append({"username": bucket['key'], "posts": bucket['doc_count']})

            posts_by_date = {}
            for bucket in date_agg['aggregations']['posts_by_date']['buckets']:
                date_key = bucket['key_as_string'][:10]  # Extract date part
                posts_by_date[date_key] = bucket['doc_count']

            return {
                "total_posts": total_posts,
                "posts_by_provider": posts_by_provider,
                "top_users": top_users,
                "posts_by_date": posts_by_date,
                "note": "Analytics based on extracted searchable fields. Original post structures are preserved in search results."
            }

        except Exception as e:
            logger.error(f"Error getting analytics: {e}")
            return {
                "total_posts": 0,
                "posts_by_provider": {},
                "top_users": [],
                "posts_by_date": {},
                "note": "Error retrieving analytics"
            }
