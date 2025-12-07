#!/usr/bin/env python3
"""
Hotspot Deduplication Manager Module
Uses SQLite to store historical hotspots, supports URL exact match and topic similarity match
"""

import os
import re
import sqlite3
import json
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional, Tuple


class DedupManager:
    """Hotspot Deduplication Manager"""
    
    def __init__(
        self, 
        db_path: str = "hotspots.db",
        similarity_threshold: float = 0.7,
        dedup_window_hours: int = 24
    ):
        """
        Initialize dedup manager
        
        Args:
            db_path: SQLite database file path
            similarity_threshold: Topic similarity threshold (0-1), above this is duplicate
            dedup_window_hours: Dedup time window (hours), only compare with hotspots within this time
        """
        self.db_path = db_path
        self.similarity_threshold = similarity_threshold
        self.dedup_window_hours = dedup_window_hours
        self._init_db()
    
    def _normalize_url(self, url: str) -> str:
        """
        Normalize URL, handle twitter.com and x.com as synonyms
        
        Args:
            url: Original URL
            
        Returns:
            Normalized URL
        """
        if not url:
            return url
        
        # Unify twitter.com to x.com
        url = url.replace("twitter.com", "x.com")
        url = url.replace("www.x.com", "x.com")
        url = url.replace("www.twitter.com", "x.com")
        
        # Remove trailing slash
        url = url.rstrip("/")
        
        # Remove common tracking parameters
        if "?" in url:
            base_url = url.split("?")[0]
            return base_url
        
        return url
    
    def _extract_tweet_id(self, url: str) -> Optional[str]:
        """
        Extract tweet ID from Twitter/X URL
        
        Args:
            url: Twitter/X URL
            
        Returns:
            Tweet ID or None
        """
        if not url:
            return None
        
        # Match twitter.com or x.com status link
        # Format: https://x.com/username/status/1234567890
        match = re.search(r'(?:twitter\.com|x\.com)/\w+/status/(\d+)', url)
        if match:
            return match.group(1)
        
        return None
    
    def _init_db(self):
        """Initialize database table"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS hotspots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT NOT NULL,
                topic_keywords TEXT NOT NULL,
                source_urls TEXT,
                tweet_ids TEXT,
                related_entities TEXT,
                created_at TEXT NOT NULL,
                raw_data TEXT
            )
        ''')
        
        # Try to add tweet_ids column (backward compatibility)
        try:
            cursor.execute('ALTER TABLE hotspots ADD COLUMN tweet_ids TEXT')
        except sqlite3.OperationalError:
            pass  # Column already exists
        
        # Create index for faster queries
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_created_at ON hotspots(created_at)
        ''')
        
        conn.commit()
        conn.close()
    
    def _extract_keywords(self, text: str) -> set:
        """
        Extract keywords from text (for similarity calculation)
        
        Args:
            text: Input text
            
        Returns:
            Keyword set
        """
        if not text:
            return set()
        
        # Convert to lowercase
        text = text.lower()
        
        # Extract English words
        english_words = set(re.findall(r'[a-zA-Z0-9]+', text))
        
        return english_words
    
    def _calculate_similarity(self, keywords1: set, keywords2: set) -> float:
        """
        Calculate Jaccard similarity between two keyword sets
        
        Args:
            keywords1: First keyword set
            keywords2: Second keyword set
            
        Returns:
            Similarity (0-1)
        """
        if not keywords1 or not keywords2:
            return 0.0
        
        intersection = len(keywords1 & keywords2)
        union = len(keywords1 | keywords2)
        
        if union == 0:
            return 0.0
        
        return intersection / union
    
    def _extract_urls_and_ids(self, hotspot: Dict[str, Any]) -> Tuple[List[str], List[str]]:
        """
        Extract all URLs and tweet IDs from hotspot data
        
        Args:
            hotspot: Hotspot data
            
        Returns:
            (normalized URL list, tweet ID list)
        """
        urls = []
        tweet_ids = []
        
        # Extract from referenced_tweets
        tweets = hotspot.get("referenced_tweets", [])
        for tweet in tweets:
            url = tweet.get("tweet_url", "")
            if url:
                normalized_url = self._normalize_url(url)
                urls.append(normalized_url)
                
                tweet_id = self._extract_tweet_id(url)
                if tweet_id:
                    tweet_ids.append(tweet_id)
        
        # Extract from intel_content sources
        intel = hotspot.get("intel_content", {})
        sources = intel.get("sources", [])
        for source in sources:
            url = source.get("url", "")
            if url:
                normalized_url = self._normalize_url(url)
                urls.append(normalized_url)
                
                tweet_id = self._extract_tweet_id(url)
                if tweet_id:
                    tweet_ids.append(tweet_id)
        
        return urls, tweet_ids
    
    def _get_recent_hotspots(self) -> List[Tuple[int, str, set, List[str], List[str]]]:
        """
        Get historical hotspots within time window
        
        Returns:
            List of (id, topic, keywords_set, urls_list, tweet_ids_list)
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Calculate time window
        cutoff_time = datetime.now(timezone.utc) - timedelta(hours=self.dedup_window_hours)
        cutoff_str = cutoff_time.isoformat()
        
        cursor.execute('''
            SELECT id, topic, topic_keywords, source_urls, tweet_ids 
            FROM hotspots 
            WHERE created_at >= ?
        ''', (cutoff_str,))
        
        results = []
        for row in cursor.fetchall():
            hotspot_id, topic, keywords_json, urls_json, tweet_ids_json = row
            keywords = set(json.loads(keywords_json)) if keywords_json else set()
            urls = json.loads(urls_json) if urls_json else []
            tweet_ids = json.loads(tweet_ids_json) if tweet_ids_json else []
            results.append((hotspot_id, topic, keywords, urls, tweet_ids))
        
        conn.close()
        return results
    
    def is_duplicate(self, hotspot: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        """
        Check if hotspot is duplicate
        
        Triple dedup strategy:
        1. Tweet ID match (most reliable)
        2. URL exact match
        3. Topic similarity match
        
        Args:
            hotspot: Hotspot data
            
        Returns:
            (is_duplicate, reason)
        """
        topic = hotspot.get("topic", "")
        new_urls, new_tweet_ids = self._extract_urls_and_ids(hotspot)
        new_keywords = self._extract_keywords(topic)
        
        # Get historical hotspots
        recent_hotspots = self._get_recent_hotspots()
        
        for _, old_topic, old_keywords, old_urls, old_tweet_ids in recent_hotspots:
            # 1. Tweet ID match (most reliable)
            if new_tweet_ids and old_tweet_ids:
                common_ids = set(new_tweet_ids) & set(old_tweet_ids)
                if common_ids:
                    return True, f"Tweet ID duplicate: {list(common_ids)[0]}"
            
            # 2. URL exact match (already normalized)
            if new_urls and old_urls:
                common_urls = set(new_urls) & set(old_urls)
                if common_urls:
                    return True, f"URL duplicate: {list(common_urls)[0]}"
            
            # 3. Topic similarity match
            similarity = self._calculate_similarity(new_keywords, old_keywords)
            if similarity >= self.similarity_threshold:
                return True, f"Topic similar ({similarity:.0%}): {old_topic[:30]}..."
        
        return False, None
    
    def save_hotspot(self, hotspot: Dict[str, Any]):
        """
        Save hotspot to database
        
        Args:
            hotspot: Hotspot data
        """
        topic = hotspot.get("topic", "")
        keywords = list(self._extract_keywords(topic))
        urls, tweet_ids = self._extract_urls_and_ids(hotspot)
        entities = hotspot.get("related_entities", [])
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO hotspots (topic, topic_keywords, source_urls, tweet_ids, related_entities, created_at, raw_data)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            topic,
            json.dumps(keywords, ensure_ascii=False),
            json.dumps(urls, ensure_ascii=False),
            json.dumps(tweet_ids, ensure_ascii=False),
            json.dumps(entities, ensure_ascii=False),
            datetime.now(timezone.utc).isoformat(),
            json.dumps(hotspot, ensure_ascii=False)
        ))
        
        conn.commit()
        conn.close()
    
    def filter_duplicates(self, hotspots: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Filter duplicate hotspots
        
        Args:
            hotspots: Hotspot list
            
        Returns:
            (new_hotspots, duplicate_hotspots)
        """
        new_hotspots = []
        duplicate_hotspots = []
        
        for hotspot in hotspots:
            is_dup, reason = self.is_duplicate(hotspot)
            
            if is_dup:
                duplicate_hotspots.append({
                    "hotspot": hotspot,
                    "reason": reason
                })
            else:
                new_hotspots.append(hotspot)
                # Save to database to prevent duplicates within same batch
                self.save_hotspot(hotspot)
        
        return new_hotspots, duplicate_hotspots
    
    def get_stats(self) -> Dict[str, Any]:
        """
        Get dedup statistics
        
        Returns:
            Statistics dictionary
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Total count
        cursor.execute('SELECT COUNT(*) FROM hotspots')
        total_count = cursor.fetchone()[0]
        
        # Last 24 hours
        cutoff_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        cursor.execute('SELECT COUNT(*) FROM hotspots WHERE created_at >= ?', (cutoff_24h,))
        last_24h_count = cursor.fetchone()[0]
        
        # Last hour
        cutoff_1h = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        cursor.execute('SELECT COUNT(*) FROM hotspots WHERE created_at >= ?', (cutoff_1h,))
        last_1h_count = cursor.fetchone()[0]
        
        # Recent hotspots
        cursor.execute('SELECT topic, created_at FROM hotspots ORDER BY created_at DESC LIMIT 5')
        recent = cursor.fetchall()
        
        conn.close()
        
        return {
            "total_hotspots": total_count,
            "last_24h": last_24h_count,
            "last_1h": last_1h_count,
            "recent_topics": [{"topic": r[0], "time": r[1]} for r in recent]
        }
    
    def cleanup_old_records(self, keep_days: int = 7):
        """
        Clean up old records
        
        Args:
            keep_days: Days to keep
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
        cursor.execute('DELETE FROM hotspots WHERE created_at < ?', (cutoff,))
        
        deleted = cursor.rowcount
        conn.commit()
        conn.close()
        
        return deleted

