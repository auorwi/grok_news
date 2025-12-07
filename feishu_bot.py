#!/usr/bin/env python3
"""
Feishu Bot - Crypto Hotspot Push Module
Formats hotspot data as Feishu card messages and pushes to group chat
"""

import os
import time
import hmac
import hashlib
import base64
import requests
from typing import List, Dict, Optional
from datetime import datetime
from dotenv import load_dotenv


class FeishuBot:
    """Feishu Message Push Bot"""

    def __init__(self, webhook_url: str = None, secret: str = None):
        """
        Initialize Feishu bot

        Args:
            webhook_url: Feishu bot Webhook URL (optional, read from env)
            secret: Signature key (optional, read from env)
        """
        load_dotenv()

        self.webhook_url = webhook_url or os.getenv("feishu_webhook_url")
        self.secret = secret or os.getenv("feishu_webhook_key")

        if not self.webhook_url:
            raise ValueError("Feishu webhook URL not found, please configure feishu_webhook_url in .env")

    def _generate_sign(self, timestamp: str) -> Optional[str]:
        """
        Generate signature (if key is configured)

        Args:
            timestamp: Timestamp string

        Returns:
            Signature string, None if no key configured
        """
        if not self.secret:
            return None

        string_to_sign = f"{timestamp}\n{self.secret}"
        hmac_code = hmac.new(
            string_to_sign.encode("utf-8"),
            digestmod=hashlib.sha256
        ).digest()
        return base64.b64encode(hmac_code).decode("utf-8")

    def _get_urgency_emoji(self, urgency: str) -> str:
        """Get emoji based on urgency level"""
        emoji_map = {
            "Breaking": "🚨",
            "Urgent": "🔥",
            "High": "⚠️",
            "Normal": "📌",
            "Low": "📝"
        }
        return emoji_map.get(urgency, "📰")

    def _get_header_color(self, avg_score: float) -> str:
        """
        Get card header color based on average heat score

        Args:
            avg_score: Average heat score

        Returns:
            Color name
        """
        if avg_score >= 90:
            return "red"
        elif avg_score >= 85:
            return "orange"
        elif avg_score >= 80:
            return "wathet"
        else:
            return "blue"

    def _format_tags(self, tags: List[str], max_count: int = 3) -> str:
        """Format tags"""
        return " ".join([f"`{tag}`" for tag in tags[:max_count]])

    def _truncate_text(self, text: str, max_length: int = 200) -> str:
        """Truncate text to specified length"""
        if len(text) <= max_length:
            return text
        return text[:max_length] + "..."

    def build_hotspot_card(
        self,
        hotspots: List[Dict],
        title: str = "🚀 Crypto Market Hotspots",
        simple_mode: bool = False
    ) -> Dict:
        """
        Build Feishu card message

        Args:
            hotspots: Hotspot list
            title: Card title
            simple_mode: Whether to use simple mode

        Returns:
            Feishu card message body
        """
        if simple_mode:
            return self._build_simple_card(hotspots, title)
        else:
            return self._build_detailed_card(hotspots, title)

    def _convert_to_utc8(self, utc_time_str: str) -> str:
        """Convert UTC time string to UTC+8 time"""
        from datetime import timedelta
        
        try:
            if utc_time_str.endswith("Z"):
                utc_time_str = utc_time_str[:-1]
            utc_time = datetime.fromisoformat(utc_time_str)
            utc8_time = utc_time + timedelta(hours=8)
            return utc8_time.strftime("%m-%d %H:%M")
        except Exception:
            return ""

    def _format_faq(self, faq_list: List[Dict]) -> str:
        """Format FAQ list as Markdown string"""
        if not faq_list:
            return ""
        
        lines = []
        for i, faq in enumerate(faq_list, 1):
            question = faq.get("question", "")
            answer = faq.get("answer", "")
            if question and answer:
                lines.append(f"**Q{i}: {question}**")
                lines.append(f"A: {answer}")
                lines.append("")
        
        return "\n".join(lines).strip()

    def _build_detailed_card(self, hotspots: List[Dict], title: str) -> Dict:
        """Build detailed card"""
        elements = []

        # Calculate average heat score
        scores = [h.get("heat_score", {}).get("overall_score", 0) for h in hotspots]
        avg_score = sum(scores) / len(scores) if scores else 0

        # Add header time
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M")
        elements.append({
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"⏰ Updated: {current_time}"
            }
        })

        elements.append({"tag": "hr"})

        # Iterate hotspots
        for idx, hotspot in enumerate(hotspots, 1):
            # Extract data
            topic = hotspot.get("topic", "No Title")
            score = hotspot.get("heat_score", {}).get("overall_score", 0)
            urgency = hotspot.get("intel_content", {}).get("metadata", {}).get("urgency", "Normal")
            tags = hotspot.get("related_entities", [])

            # Get content
            content = hotspot.get("intel_content", {}).get("content", {})
            brief = content.get("brief", "")
            analysis = content.get("analysis", "")
            faq_list = hotspot.get("intel_content", {}).get("faq_schema", [])

            # Get source URL and publish time
            source_url = ""
            publish_time_str = ""
            tweets = hotspot.get("referenced_tweets", [])
            if tweets:
                source_url = tweets[0].get("tweet_url", "")
                utc_time_str = tweets[0].get("published_time", "")
                if utc_time_str:
                    publish_time_str = self._convert_to_utc8(utc_time_str)

            # Urgency emoji
            emoji = self._get_urgency_emoji(urgency)

            # Title line
            elements.append({
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**{emoji} {idx}. {topic}**"
                }
            })

            # Heat score + publish time
            time_str = f" ｜ 🕐 {publish_time_str}" if publish_time_str else ""
            elements.append({
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"🔥 Score **{score}**{time_str}"
                }
            })

            # Brief
            if brief:
                elements.append({
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"📋 **Brief**: {brief}"
                    }
                })

            # Analysis
            if analysis:
                elements.append({
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"📊 **Analysis**: {analysis}"
                    }
                })

            # FAQ collapsible panel
            if faq_list:
                faq_content = self._format_faq(faq_list)
                elements.append({
                    "tag": "collapsible_panel",
                    "expanded": False,
                    "header": {
                        "title": {
                            "tag": "plain_text",
                            "content": "❓ Click to view FAQ"
                        }
                    },
                    "border": {
                        "color": "grey"
                    },
                    "vertical_spacing": "8px",
                    "padding": "8px 8px 8px 8px",
                    "elements": [
                        {
                            "tag": "div",
                            "text": {
                                "tag": "lark_md",
                                "content": faq_content
                            }
                        }
                    ]
                })

            # Bottom: View source button + tags
            tags_str = "   ".join(tags[:3])
            
            if source_url or tags:
                bottom_columns = []
                
                if source_url:
                    bottom_columns.append({
                        "tag": "column",
                        "width": "auto",
                        "elements": [
                            {
                                "tag": "button",
                                "text": {
                                    "tag": "plain_text",
                                    "content": "📎 View Source"
                                },
                                "type": "default",
                                "url": source_url
                            }
                        ]
                    })
                
                if tags:
                    bottom_columns.append({
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "vertical_align": "center",
                        "elements": [
                            {
                                "tag": "div",
                                "text": {
                                    "tag": "lark_md",
                                    "content": tags_str
                                }
                            }
                        ]
                    })
                
                elements.append({
                    "tag": "column_set",
                    "flex_mode": "none",
                    "background_style": "default",
                    "horizontal_spacing": "default",
                    "columns": bottom_columns
                })

            # Divider (not for last item)
            if idx < len(hotspots):
                elements.append({"tag": "hr"})

        # Footer note
        elements.append({
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": "💡 Data Source: On-chain & Social Media | For reference only, not investment advice"
                }
            ]
        })

        # Build complete card
        card = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": title
                    },
                    "template": self._get_header_color(avg_score)
                },
                "elements": elements
            }
        }

        return card

    def _build_simple_card(self, hotspots: List[Dict], title: str) -> Dict:
        """Build simple card (for frequent pushes)"""
        lines = [f"⏰ {datetime.now().strftime('%H:%M')}\n"]

        for idx, hotspot in enumerate(hotspots, 1):
            topic = hotspot.get("topic", "No Title")
            score = hotspot.get("heat_score", {}).get("overall_score", 0)

            # Get source URL
            source_url = ""
            tweets = hotspot.get("referenced_tweets", [])
            if tweets:
                source_url = tweets[0].get("tweet_url", "")

            # Add flames based on score
            flames = "🔥" * min(int(score / 30) + 1, 3)

            if source_url:
                lines.append(f"**{idx}. [{topic}]({source_url})** {flames} {score}")
            else:
                lines.append(f"**{idx}. {topic}** {flames} {score}")

        # Calculate average score
        scores = [h.get("heat_score", {}).get("overall_score", 0) for h in hotspots]
        avg_score = sum(scores) / len(scores) if scores else 0

        card = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": title
                    },
                    "template": self._get_header_color(avg_score)
                },
                "elements": [
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": "\n\n".join(lines)
                        }
                    }
                ]
            }
        }

        return card

    def send(self, message: Dict) -> Dict:
        """
        Send message to Feishu

        Args:
            message: Message body

        Returns:
            Feishu API response
        """
        payload = message.copy()

        # If signature is configured
        if self.secret:
            timestamp = str(int(time.time()))
            sign = self._generate_sign(timestamp)
            payload["timestamp"] = timestamp
            payload["sign"] = sign

        try:
            response = requests.post(
                self.webhook_url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=10
            )
            return response.json()
        except Exception as e:
            return {"code": -1, "msg": f"Send failed: {str(e)}"}

    def push_hotspots(
        self,
        hotspots: List[Dict],
        max_count: int = 5,
        sort_by_score: bool = True,
        simple_mode: bool = False,
        title: str = "🚀 Crypto Market Hotspots"
    ) -> Dict:
        """
        Push hotspots to Feishu group

        Args:
            hotspots: Hotspot list
            max_count: Max push count (1-10)
            sort_by_score: Sort by heat score
            simple_mode: Use simple mode
            title: Card title

        Returns:
            Send result
        """
        if not hotspots:
            return {"code": -1, "msg": "No hotspots to push"}

        # Limit count
        max_count = min(max(1, max_count), 10)

        # Sort by heat score
        if sort_by_score:
            hotspots = sorted(
                hotspots,
                key=lambda x: x.get("heat_score", {}).get("overall_score", 0),
                reverse=True
            )

        # Take top N
        hotspots_to_send = hotspots[:max_count]

        # Build message
        message = self.build_hotspot_card(hotspots_to_send, title, simple_mode)

        # Send
        return self.send(message)


# ==================== Usage Example ====================

if __name__ == "__main__":
    import json

    # Load config from environment
    load_dotenv()

    # Initialize bot
    bot = FeishuBot()

    # Load hotspots from JSON file
    with open("output/hotspots_20251207_2103.json", "r", encoding="utf-8") as f:
        data = json.load(f)
        hotspots = data.get("hotspot_list", [])

    # Push hotspots (detailed mode)
    result = bot.push_hotspots(
        hotspots=hotspots,
        max_count=5,
        sort_by_score=True,
        simple_mode=False,
        title="🚀 Crypto Market Hotspots"
    )

    print(f"Send result: {result}")

