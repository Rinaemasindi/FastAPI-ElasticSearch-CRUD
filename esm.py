from typing import Optional, Dict, Any
from elasticsearch import Elasticsearch
from datetime import datetime
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ElasticsearchManager:
    def __init__(self, host="127.0.0.1", port=9200):
        self.client = Elasticsearch(
            [f"http://{host}:{port}"],
            verify_certs=False,
            ssl_show_warn=False
        )
        self.index_name = "social_media_posts"
        
    def extract_searchable_fields(self, data: Dict[str, Any], info: dict) -> Dict[str, Any]:
        """Extract key fields for search without changing original structure"""
        searchable = {
            "provider": info.get('provider'),
            "original_data": data,
            "searchable_text": info.get('searchable_text'),
            "username": info.get('username'),
            "post_id": info.get('post_id'),
            "created_at": info.get('created_at')
        }
        return searchable
    
    async def initialize(self):
        """Initialize Elasticsearch index with proper mappings for original structures"""
        try:
            # Test connection by getting cluster info
            cluster_info = self.client.info()
            logger.info(f"Connected to Elasticsearch cluster: {cluster_info['cluster_name']}")
                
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
        except Exception as e:
            logger.error(f"Failed to initialize Elasticsearch: {e}")
            raise ConnectionError(f"Elasticsearch connection failed: {e}")

    def insert_raw_post(self, info: dict, data: Dict[str, Any]) -> bool:
        """
        Insert a social media post into Elasticsearch while preserving the original JSON structure.
        Args:
            info (dict): Metadata about the post containing:
                - provider (str): The social media platform ('twitter', 'instagram', 'reddit', etc.)
                - searchable_text (str): Combined text content for full-text search
                - username (str): The author's username/handle
                - post_id (str): Unique identifier for the post on the platform
                - created_at (str): ISO format timestamp of when the post was created
                
            data (Dict[str, Any]): The complete, unmodified JSON data structure from the
                social media platform's API response. This preserves all original fields,
                nested objects, and platform-specific metadata.
        
        Returns:
            bool: True if the post was successfully inserted or updated in Elasticsearch,
                  False if an error occurred during insertion.
        """
        try:
            # Extract minimal searchable fields but keep original structure
            searchable_doc = self.extract_searchable_fields(data, info)
            
            response = self.client.index(
                index=self.index_name,
                id=f"{info.get('provider')}_{searchable_doc['post_id']}_{hash(str(data))}",
                body=searchable_doc
            )
            return response['result'] in ['created', 'updated']
        except Exception as e:
            logger.error(f"Error inserting raw post: {e}")
            return False

    def search_posts(self, keyword: Optional[str] = None, is_profile_search: bool = False, 
                    provider: Optional[str] = None, post_id: Optional[str] = None,
                    limit: Optional[int] = None, start_date: Optional[str] = None, 
                    end_date: Optional[str] = None) -> Dict[str, Any]:
        """Search posts by keyword, returning original JSON structures"""
        try:
            # Build base query
            if post_id:
                # Search by specific post ID (highest priority)
                query = {
                    "bool": {
                        "must": [
                            {"term": {"post_id": post_id}}
                        ],
                        "filter": []
                    }
                }
            elif keyword is None or keyword == "*" or keyword.strip() == "":
                # No keyword - match all documents
                query = {
                    "bool": {
                        "must": [{"match_all": {}}],
                        "filter": []
                    }
                }
            elif is_profile_search:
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
                        ],
                        "filter": []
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
                        ],
                        "filter": []
                    }
                }

            # Add provider filter if specified
            if provider:
                query["bool"]["filter"].append({"term": {"provider": provider}})

            # Add date range filter if specified
            if start_date or end_date:
                date_range = {}
                if start_date:
                    date_range["gte"] = start_date
                if end_date:
                    date_range["lte"] = end_date + "T23:59:59"  # Include the entire end date
                
                query["bool"]["filter"].append({
                    "range": {
                        "created_at": date_range
                    }
                })

            search_body = {
                "query": query,
                "sort": [{"created_at": {"order": "desc"}}]
            }

            # Add size limit only if specified
            if limit is not None:
                search_body["size"] = limit
            else:
                # For unlimited results, use scroll API for large datasets
                search_body["size"] = 10000  # Max size per scroll

            posts = []
            profiles = set()
            total_took = 0

            if limit is not None:
                # Limited search - single request
                response = self.client.search(index=self.index_name, body=search_body)
                
                for hit in response['hits']['hits']:
                    original_post = hit['_source']['original_data']
                    posts.append(original_post)
                    profiles.add(hit['_source']['username'])
                
                total_count = response['hits']['total']['value']
                total_took = response['took']
            else:
                # Unlimited search - use scroll API for large datasets
                response = self.client.search(
                    index=self.index_name, 
                    body=search_body,
                    scroll='2m'  # Keep scroll context for 2 minutes
                )
                
                scroll_id = response['_scroll_id']
                total_count = response['hits']['total']['value']
                total_took = response['took']
                
                # Process first batch
                for hit in response['hits']['hits']:
                    original_post = hit['_source']['original_data']
                    posts.append(original_post)
                    profiles.add(hit['_source']['username'])
                
                # Continue scrolling if there are more results
                while len(response['hits']['hits']) > 0:
                    try:
                        response = self.client.scroll(scroll_id=scroll_id, scroll='2m')
                        if not response['hits']['hits']:
                            break
                            
                        for hit in response['hits']['hits']:
                            original_post = hit['_source']['original_data']
                            posts.append(original_post)
                            profiles.add(hit['_source']['username'])
                    except Exception as e:
                        logger.warning(f"Scroll error: {e}")
                        break
                
                # Clear scroll context
                try:
                    self.client.clear_scroll(scroll_id=scroll_id)
                except:
                    pass

            result = {
                "total": total_count,
                "posts": posts,  # Original JSON structures preserved
                "took": total_took,
                "returned": len(posts)  # Actual number of posts returned
            }

            if is_profile_search:
                result["profiles"] = list(profiles)

            return result

        except Exception as e:
            logger.error(f"Error searching posts: {e}")
            return {"total": 0, "posts": [], "took": 0}

    def get_posts_by_provider(self, provider: str, limit: int = 100) -> Dict[str, Any]:
        """Get all posts by a specific provider"""
        try:
            search_body = {
                "query": {
                    "term": {"provider": provider}
                },
                "size": limit,
                "sort": [{"created_at": {"order": "desc"}}]
            }

            response = self.client.search(index=self.index_name, body=search_body)
            
            posts = []
            for hit in response['hits']['hits']:
                # Return the original_data (preserving original structure)
                original_post = hit['_source']['original_data']
                posts.append(original_post)

            return {
                "total": response['hits']['total']['value'],
                "posts": posts,
                "took": response['took']
            }

        except Exception as e:
            logger.error(f"Error getting posts by provider: {e}")
            return {"total": 0, "posts": [], "took": 0}

    def get_analytics(self) -> Dict[str, Any]:
        """Get comprehensive analytics about stored posts using original data"""
        try:
            total_response = self.client.count(index=self.index_name)
            total_posts = total_response['count']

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

            posts_by_provider = {}
            for bucket in provider_agg['aggregations']['providers']['buckets']:
                posts_by_provider[bucket['key']] = bucket['doc_count']

            top_users = []
            for bucket in users_agg['aggregations']['users']['buckets']:
                top_users.append({"username": bucket['key'], "posts": bucket['doc_count']})

            posts_by_date = {}
            for bucket in date_agg['aggregations']['posts_by_date']['buckets']:
                date_key = bucket['key_as_string'][:10] 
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
