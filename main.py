#!/usr/bin/env python3
"""
Crypto Hotspot Discovery + Notification - Main Program
Integrates Grok hotspot discovery, deduplication, and notification features
"""

import os
import sys
import json
import argparse
import requests
import signal
from typing import Dict, Any, Optional, List
from datetime import datetime, timezone
from dotenv import load_dotenv

# Import dedup manager and Feishu bot
from dedup_manager import DedupManager
from feishu_bot import FeishuBot

# API Endpoints
OPENROUTER_RESPONSES_API = "https://openrouter.ai/api/v1/responses"
OPENROUTER_CHAT_API = "https://openrouter.ai/api/v1/chat/completions"

# Model Configuration
GROK_MODEL = "x-ai/grok-4.1-fast"
GPT_OPTIMIZE_MODEL = "openai/gpt-5.1"

# Preset Configuration
DEFAULT_PRESET_ID = "@preset/grok-news"

# Default Parameters
DEFAULT_MAX_RESULTS = 20
DEFAULT_TIMEOUT = 90   # 1.5 minutes per API request
DEFAULT_HOURS = 4
GLOBAL_TIMEOUT = 120   # 2 minutes total per attempt
MAX_RETRIES = 2        # Retry once on timeout, then exit
MAX_JSON_SIZE = 10 * 1024 * 1024  # 10MB

# Dedup Parameters
DEFAULT_SIMILARITY_THRESHOLD = 0.7
DEFAULT_DEDUP_WINDOW_HOURS = 24
DEFAULT_DB_PATH = "hotspots.db"

# Filter Parameters
DEFAULT_MIN_SCORE = 80
DEFAULT_MAX_PUSH_COUNT = 5


# Global Timeout Control
class ProgramTimeoutError(Exception):
    """Program global timeout exception"""
    pass


def timeout_handler(signum, frame):
    """Timeout signal handler"""
    raise ProgramTimeoutError(f"Program execution exceeded {GLOBAL_TIMEOUT} seconds, forced exit")


def get_api_key() -> str:
    """Get OpenRouter API Key from environment variable"""
    load_dotenv()
    key = os.getenv("open_router_key") or os.getenv("OPENROUTER_API_KEY")
    if not key:
        print("❌ Error: API Key not found", file=sys.stderr)
        print("Please set open_router_key or OPENROUTER_API_KEY in .env file", file=sys.stderr)
        sys.exit(1)
    return key


def load_prompt_template() -> str:
    """Load prompt.text template"""
    prompt_file = "prompt.text"
    try:
        with open(prompt_file, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        print(f"❌ Error: {prompt_file} not found", file=sys.stderr)
        sys.exit(1)


def get_json_schema() -> str:
    """Get the JSON Schema definition for output format"""
    return '''
========================================
Output JSON Schema (Only Valid Format)
========================================

Final output must be valid JSON with these exact field names.

⚠️ Pay attention to "intel_content" nesting:
- `intel_content` has 4 sibling fields: `content`, `faq_schema`, `metadata`, `sources`
- `faq_schema` must be at SAME LEVEL as `content`, NOT inside `content`
- Wrong: `intel_content.content.faq_schema` ❌
- Correct: `intel_content.faq_schema` ✅

{
  "timestamp": "<UTC time of generation (ISO8601, e.g., 2025-12-04T12:00:00Z)>",
  "hotspot_list": [
    {
      "topic": "One sentence summarizing the hotspot, including asset name and core action",
      "why_important": "2-3 sentences explaining significance to market/narrative/liquidity, no price prediction or investment advice",
      "source_type": "media / on_chain / project_announcement / regulatory / kol_opinion",
      "related_entities": ["Related tokens/protocols/people/institutions, e.g., Bitcoin", "BTC", "BlackRock"],
      "narrative_stage": "emerging / accelerating / mature / fading",
      "impact_type": ["price", "narrative", "technical", "regulatory", "liquidity", "market_confidence"],
      "referenced_tweets": [
        {
          "author": "@username",
          "published_time": "<UTC time, ISO8601>",
          "original_text": "<Keep original English, do not translate or truncate key sentences>",
          "tweet_url": "<Tweet URL>",
          "verification_status": "confirmed / pending_verification"
        }
      ],
      "key_facts": [
        "Each item is a fact statement with evidence in sources",
        "Include time, amount, subject, action and other key info"
      ],
      "predicted_search_terms": [
        "Predicted keywords users might search in 7-30 days, e.g., 'Solana ETF launch 2025'",
        "Combine asset name + event type + time/location"
      ],
      "heat_score": {
        "media_authority": "High / Medium / Low",
        "engagement_index": "High / Medium / Low",
        "onchain_data_support": "High / Medium / Low",
        "trend_momentum": "High / Medium / Low",
        "overall_score": "Integer 0-100"
      },
      "intel_content": {
        "content": {
          "headline": "Headline (15-25 words, include asset name + 1 key number or time)",
          "brief": "≤200 words, 5W1H facts only, no predictions or value judgments.",
          "analysis": "200-350 words, cover capital/chip/contagion/time dimensions, include at least one If-Then condition, no investment advice."
        },
        "faq_schema": [
          {
            "question": "Common question about this hotspot (What / Why / How)",
            "answer": "Structured answer with at least 1 number (time/amount/quantity), no investment advice.",
            "keywords": ["Long-tail keywords highly relevant to this Q&A"]
          }
        ],
        "metadata": {
          "timestamp": "This intel generation time (ISO8601 UTC)",
          "source_type": "media / on_chain / project_announcement / regulatory / kol_opinion",
          "urgency": "Breaking / Urgent / Normal",
          "tags": ["Chain name", "Sector tag", "Event type tag, e.g., DeFi, ETF, Upgrade, Unlock"],
          "related_assets": [
            { "name": "Asset name, e.g., Bitcoin", "symbol": "BTC" }
          ],
          "language": "en-US",
          "content_type": "trading_intel"
        },
        "sources": [
          {
            "type": "tweet / article / onchain / official_announcement / others",
            "author": "Source author or institution name, e.g., Cointelegraph, Lookonchain, Binance",
            "url": "Original link",
            "published_time": "Original publish time (ISO8601 UTC)"
          }
        ]
      }
    }
  ]
}

Strictly follow all rules above. Output valid JSON only. No commentary, no markdown, no explanations.
'''


def build_scan_instruction(focus_area: str = "all", hours: int = DEFAULT_HOURS) -> str:
    """Build dynamic scan instruction (used with preset)"""
    current_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    
    scan_instruction = f"""
Current Time: {current_time} (UTC)

========================================
Current Scan Task
========================================

Please follow the above rules to scan crypto market hotspots from the past **{hours} hours**.

⚠️ Important Timeliness Requirements:
- Only focus on events from the past {hours} hours
- If information publish time exceeds {hours} hours, ignore it
- Prioritize the latest, most immediate hotspots

Priority Information Sources:
1. News Media: @WatcherGuru, @WuBlockchain, @Cointelegraph, @TheBlock__, @BitcoinNews,
   @DecryptMedia, @Bankless, @beincrypto, @Blockworks_, @Utoday_en, @CoinGapeMedia
2. On-chain Analytics: @ArkhamIntel, @Lookonchain, @WhaleChart, @PeckShield, @spotonchain
3. Exchange Official: @binance, @OKX, @BingXOfficial, @coinbase
4. Project/Protocol: @ethereum, @solana, @Uniswap, @AaveAave
5. High-Influence KOL: @elonmusk, @cz_binance, @VitalikButerin, @saylor, @APompliano

{'Focus Area: ' + focus_area if focus_area != "all" else ''}

Monitoring Focus:
✓ Breaking news (regulation, hacks, collapses)
✓ Price movements and on-chain anomalies
✓ Major project announcements
✓ High-influence figure statements
✓ ETF developments
✓ Large fund flows

Please select **3-5** hotspots with the most trading and narrative value, output in the JSON Schema format above.
"""
    return scan_instruction


def build_full_prompt(template: str, focus_area: str = "all", hours: int = DEFAULT_HOURS) -> str:
    """Build complete prompt (traditional mode without preset)"""
    current_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    # Replace time placeholder
    prompt = template.replace("{current_time}", current_time)

    # Add scan instruction
    scan_instruction = build_scan_instruction(focus_area, hours)

    return prompt + scan_instruction


def build_preset_prompt(preset_id: str, focus_area: str = "all", hours: int = DEFAULT_HOURS) -> str:
    """Build prompt using preset (preset mode)
    
    Structure:
    1. @preset/id - references the preset with role definition and rules
    2. JSON Schema - output format definition (local, for precise control)
    3. Scan instruction - dynamic task with time and focus
    """
    json_schema = get_json_schema()
    scan_instruction = build_scan_instruction(focus_area, hours)
    
    # OpenRouter preset format: @preset/id followed by local content
    return f"{preset_id}\n{json_schema}\n{scan_instruction}"


def clean_json_text(text: str) -> str:
    """Clean common format errors in JSON text"""
    import re

    # Remove trailing commas
    text = re.sub(r',(\s*[}\]])', r'\1', text)

    # Fix consecutive commas
    text = re.sub(r',,+', ',', text)

    # Fix missing commas between fields
    text = re.sub(r'"\s*\n\s*"', '",\n"', text)

    return text


def parse_json_from_text(text: str, debug: bool = False) -> Optional[Dict[str, Any]]:
    """Extract and parse JSON from text with enhanced error handling"""
    if not text:
        if debug:
            print("🐛 Parse: Text is empty", file=sys.stderr)
        return None

    # Method 1: Direct parse
    try:
        result = json.loads(text)
        if debug:
            print("🐛 Parse: Method 1 success (direct parse)")
        return result
    except json.JSONDecodeError as e:
        if debug:
            print(f"🐛 Parse: Method 1 failed - {str(e)}")

    # Method 1.5: Clean then try
    try:
        cleaned_text = clean_json_text(text)
        result = json.loads(cleaned_text)
        if debug:
            print("🐛 Parse: Method 1.5 success (cleaned parse)")
        return result
    except json.JSONDecodeError as e:
        if debug:
            print(f"🐛 Parse: Method 1.5 failed - {str(e)}")

    # Method 2: Extract ```json code block
    if "```json" in text:
        start = text.find("```json") + 7
        end = text.find("```", start)
        if end != -1:
            json_text = text[start:end].strip()
            try:
                result = json.loads(json_text)
                if debug:
                    print("🐛 Parse: Method 2 success (```json block)")
                return result
            except json.JSONDecodeError as e:
                if debug:
                    print(f"🐛 Parse: Method 2 failed - {str(e)}")
                try:
                    cleaned = clean_json_text(json_text)
                    result = json.loads(cleaned)
                    if debug:
                        print("🐛 Parse: Method 2.5 success (block cleaned)")
                    return result
                except json.JSONDecodeError:
                    pass

    # Method 3: Extract first complete JSON object (nested support)
    start = text.find("{")
    if start != -1:
        brace_count = 0
        in_string = False
        escape = False

        for i in range(start, len(text)):
            char = text[i]

            if escape:
                escape = False
                continue

            if char == '\\':
                escape = True
                continue

            if char == '"' and not escape:
                in_string = not in_string
                continue

            if not in_string:
                if char == '{':
                    brace_count += 1
                elif char == '}':
                    brace_count -= 1
                    if brace_count == 0:
                        json_text = text[start:i+1]
                        try:
                            result = json.loads(json_text)
                            if debug:
                                print("🐛 Parse: Method 3 success (brace matching)")
                            return result
                        except json.JSONDecodeError:
                            try:
                                cleaned = clean_json_text(json_text)
                                result = json.loads(cleaned)
                                if debug:
                                    print("🐛 Parse: Method 3.5 success (brace match cleaned)")
                                return result
                            except json.JSONDecodeError:
                                pass
                        break

    # Method 4: Try to find last complete JSON object
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        json_text = text[start:end+1]
        try:
            result = json.loads(json_text)
            if debug:
                print("🐛 Parse: Method 4 success (first-last brace)")
            return result
        except json.JSONDecodeError:
            try:
                cleaned = clean_json_text(json_text)
                result = json.loads(cleaned)
                if debug:
                    print("🐛 Parse: Method 4.5 success (first-last cleaned)")
                return result
            except json.JSONDecodeError:
                pass

    if debug:
        print("🐛 Parse: All methods failed", file=sys.stderr)
        print(f"🐛 Text start: {text[:100]}", file=sys.stderr)
        print(f"🐛 Text end: {text[-100:]}", file=sys.stderr)

    return None


def discover_hotspots(
    api_key: str,
    prompt: str,
    max_results: int,
    timeout: int,
    debug: bool = False
) -> Optional[Dict[str, Any]]:
    """Use Grok + Web Search to discover hotspots"""
    print("=" * 70)
    print("🔍 Grok Hotspot Discovery Tool")
    print("=" * 70)
    print(f"   Model: {GROK_MODEL}")
    print(f"   Search Results: {max_results}")
    print(f"   Timeout: {timeout}s")
    print(f"   Debug Mode: {'ON' if debug else 'OFF'}")
    print("-" * 70)

    payload = {
        "model": GROK_MODEL,
        "input": prompt,
        "max_output_tokens": 8000,
        "plugins": [{"id": "web", "max_results": max_results}]
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    print("📡 Calling Grok API...")

    try:
        resp = requests.post(
            OPENROUTER_RESPONSES_API,
            headers=headers,
            data=json.dumps(payload),
            timeout=timeout
        )
        resp.raise_for_status()
        response = resp.json()

        # Debug mode: save full response
        if debug:
            debug_file = f"debug_response_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            with open(debug_file, "w", encoding="utf-8") as f:
                json.dump(response, f, indent=2, ensure_ascii=False)
            print(f"🐛 Debug: Full response saved to {debug_file}")

        # Extract text content
        msg = next(
            (o for o in response.get("output", []) if o.get("type") == "message"),
            None
        )
        if not msg:
            print("❌ Error: Message content not found", file=sys.stderr)
            return None

        out = next(
            (c for c in msg.get("content", []) if c.get("type") == "output_text"),
            None
        )
        if not out:
            print("❌ Error: Output text not found", file=sys.stderr)
            return None

        text = out.get("text", "")

        # Debug mode: save raw text
        if debug:
            debug_text_file = f"debug_text_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            with open(debug_text_file, "w", encoding="utf-8") as f:
                f.write(text)
            print(f"🐛 Debug: Raw text saved to {debug_text_file}")

        # Parse JSON
        parsed = parse_json_from_text(text, debug=debug)
        if parsed:
            hotspot_count = len(parsed.get("hotspot_list", []))
            print(f"✅ Found {hotspot_count} hotspots")

            # Print token usage
            usage = response.get("usage", {})
            if usage:
                input_tokens = usage.get("input_tokens", "N/A")
                output_tokens = usage.get("output_tokens", "N/A")
                total_tokens = usage.get("total_tokens", "N/A")
                print(f"📊 Token Usage: Input {input_tokens} | Output {output_tokens} | Total {total_tokens}")
        else:
            print("❌ Error: Failed to parse JSON response", file=sys.stderr)

        return parsed

    except requests.HTTPError as e:
        print(f"❌ HTTP Error: {e.response.status_code}", file=sys.stderr)
        print(f"Response: {e.response.text}", file=sys.stderr)
        return None
    except requests.RequestException as e:
        print(f"❌ Network Error: {str(e)}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"❌ Unknown Error: {str(e)}", file=sys.stderr)
        if debug:
            import traceback
            traceback.print_exc()
        return None


def filter_hotspots_by_criteria(
    hotspots: List[Dict],
    min_score: int = 0,
    only_urgent: bool = False
) -> List[Dict]:
    """
    Filter hotspots by criteria

    Args:
        hotspots: Hotspot list
        min_score: Minimum score (0-100)
        only_urgent: Only keep urgent hotspots

    Returns:
        Filtered hotspot list
    """
    filtered = []

    for hotspot in hotspots:
        # Check score
        score = hotspot.get("heat_score", {}).get("overall_score", 0)
        if score < min_score:
            continue

        # Check urgency
        if only_urgent:
            urgency = hotspot.get("intel_content", {}).get("metadata", {}).get("urgency", "Normal")
            if urgency != "Urgent":
                continue

        filtered.append(hotspot)

    return filtered


def optimize_hotspot_content(
    api_key: str,
    hotspot: Dict,
    timeout: int = 60
) -> Optional[Dict]:
    """
    Use GPT to optimize all content fields of a hotspot in one API call
    
    Args:
        api_key: OpenRouter API key
        hotspot: Hotspot dict with content to optimize
        timeout: Request timeout in seconds
    
    Returns:
        Dict with optimized content fields or None if failed
    """
    # Extract content to optimize
    intel_content = hotspot.get("intel_content", {})
    content = intel_content.get("content", {})
    faq_schema = intel_content.get("faq_schema", [])
    
    # Build content structure for optimization
    content_to_optimize = {
        "headline": content.get("headline", ""),
        "brief": content.get("brief", ""),
        "analysis": content.get("analysis", ""),
        "faq": [{"question": f.get("question", ""), "answer": f.get("answer", "")} for f in faq_schema]
    }
    
    prompt = """You are a senior crypto news editor. Your audience is regular retail investors who want clear, actionable market intelligence.

The following JSON contains AI-generated news content. Your job is to polish it into publication-ready quality.

## Optimization Rules:

### 1. Content Quality
- Fix grammar errors and awkward phrasing
- Make it natural and easy to read
- Keep professional but accessible tone

### 2. Content Filtering (IMPORTANT)
Remove or rewrite any of the following:
- Illogical or contradictory statements
- Redundant/repetitive information
- Technical jargon that retail investors won't understand
- Vague filler phrases (e.g., "it remains to be seen", "time will tell")
- Speculative claims without clear attribution
- Self-referential AI artifacts (e.g., "as an AI", "based on my analysis")
- Irrelevant tangents that don't serve the main story

### 3. Output Requirements
- Keep the exact same JSON structure
- Each field should be concise - shorter is better if meaning is preserved
- If a field contains only low-quality content, simplify it to its core message
- Output ONLY the optimized JSON, no explanation or markdown wrapper

Original JSON:
""" + json.dumps(content_to_optimize, ensure_ascii=False, indent=2)
    
    payload = {
        "model": GPT_OPTIMIZE_MODEL,
        "messages": [
            {"role": "user", "content": prompt}
        ],
        "max_tokens": 3000,
        "temperature": 0.7
    }
    
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    
    try:
        resp = requests.post(
            OPENROUTER_CHAT_API,
            headers=headers,
            json=payload,
            timeout=timeout
        )
        resp.raise_for_status()
        result = resp.json()
        
        # Extract optimized content
        optimized_text = result.get("choices", [{}])[0].get("message", {}).get("content", "")
        if not optimized_text:
            return None
        
        # Parse JSON from response
        optimized_text = optimized_text.strip()
        if optimized_text.startswith("```json"):
            optimized_text = optimized_text[7:]
        if optimized_text.startswith("```"):
            optimized_text = optimized_text[3:]
        if optimized_text.endswith("```"):
            optimized_text = optimized_text[:-3]
        
        return json.loads(optimized_text.strip())
        
    except json.JSONDecodeError as e:
        print(f"   ⚠️ Failed to parse GPT response: {str(e)}")
        return None
    except Exception as e:
        print(f"   ⚠️ GPT optimization failed: {str(e)}")
        return None


def optimize_hotspots(
    api_key: str,
    hotspots: List[Dict],
    debug: bool = False
) -> List[Dict]:
    """
    Optimize hotspot content using GPT (one API call per hotspot)
    
    Args:
        api_key: OpenRouter API key
        hotspots: List of hotspots to optimize
        debug: Enable debug output
    
    Returns:
        List of hotspots with optimized content
    """
    print("\n✨ Optimizing content with GPT...")
    
    optimized_hotspots = []
    
    for i, hotspot in enumerate(hotspots, 1):
        topic = hotspot.get("topic", "N/A")[:40]
        print(f"   [{i}/{len(hotspots)}] {topic}...")
        
        # Deep copy to avoid modifying original
        optimized = json.loads(json.dumps(hotspot))
        
        # Optimize all content in one API call
        optimized_content = optimize_hotspot_content(api_key, hotspot)
        
        if optimized_content:
            # Update headline, brief, analysis
            intel_content = optimized.get("intel_content", {})
            content = intel_content.get("content", {})
            
            if optimized_content.get("headline"):
                content["headline"] = optimized_content["headline"]
            if optimized_content.get("brief"):
                content["brief"] = optimized_content["brief"]
            if optimized_content.get("analysis"):
                content["analysis"] = optimized_content["analysis"]
            
            intel_content["content"] = content
            
            # Update FAQ
            if optimized_content.get("faq"):
                faq_schema = intel_content.get("faq_schema", [])
                for j, opt_faq in enumerate(optimized_content["faq"]):
                    if j < len(faq_schema):
                        if opt_faq.get("question"):
                            faq_schema[j]["question"] = opt_faq["question"]
                        if opt_faq.get("answer"):
                            faq_schema[j]["answer"] = opt_faq["answer"]
                intel_content["faq_schema"] = faq_schema
            
            optimized["intel_content"] = intel_content
            
            if debug:
                print(f"      ✓ All content optimized")
        else:
            print(f"      ⚠️ Using original content")
        
        optimized_hotspots.append(optimized)
    
    print(f"   ✅ Optimization complete for {len(optimized_hotspots)} hotspots")
    
    return optimized_hotspots


def save_result(data: Dict[str, Any], output_file: str):
    """Save result to file"""
    # Ensure output directory exists
    output_dir = os.path.dirname(output_file)
    if output_dir and not os.path.exists(output_dir):
        os.makedirs(output_dir)
        print(f"📁 Created output directory: {output_dir}")
    
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"\n💾 Result saved to: {output_file}")


def print_summary(data: Dict[str, Any]):
    """Print hotspot summary"""
    print("\n" + "=" * 70)
    print("📊 Hotspot Discovery Summary")
    print("=" * 70)

    hotspots = data.get("hotspot_list", [])
    print(f"\n🔥 Total {len(hotspots)} hotspots\n")

    for i, hotspot in enumerate(hotspots, 1):
        print(f"{i}. {hotspot.get('topic', 'N/A')}")
        print(f"   📈 Score: {hotspot.get('heat_score', {}).get('overall_score', 'N/A')}/100")
        print(f"   📍 Source: {hotspot.get('source_type', 'N/A')}")
        print()


def main():
    parser = argparse.ArgumentParser(
        description="Crypto Hotspot Discovery Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Basic usage (discover hotspots and save)
  python %(prog)s

  # Focus on DeFi, only high score hotspots
  python %(prog)s --focus "DeFi" --min-score 85

  # Only urgent hotspots
  python %(prog)s --only-urgent

  # Debug mode
  python %(prog)s --debug
        """
    )

    # Hotspot discovery parameters
    parser.add_argument("--focus", default="all", help="Focus area")
    parser.add_argument("--hours", type=int, default=DEFAULT_HOURS,
                       help=f"Time window in hours (default: {DEFAULT_HOURS})")
    parser.add_argument("--max-results", type=int, default=DEFAULT_MAX_RESULTS,
                       help=f"Web Search max results (default: {DEFAULT_MAX_RESULTS})")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                       help=f"Request timeout in seconds (default: {DEFAULT_TIMEOUT})")
    parser.add_argument("--output",
                       default=f"output/hotspots_{datetime.now().strftime('%Y%m%d_%H%M')}.json",
                       help="Output file path")
    parser.add_argument("--debug", action="store_true",
                       help="Enable debug mode")
    
    # Preset parameters
    parser.add_argument("--use-preset", action="store_true",
                       help="Use OpenRouter preset instead of full prompt")
    parser.add_argument("--preset-id", default=DEFAULT_PRESET_ID,
                       help=f"OpenRouter preset ID (default: {DEFAULT_PRESET_ID})")

    # Dedup parameters
    parser.add_argument("--no-dedup", action="store_true",
                       help="Disable deduplication")
    parser.add_argument("--similarity", type=float, default=DEFAULT_SIMILARITY_THRESHOLD,
                       help=f"Topic similarity threshold (default: {DEFAULT_SIMILARITY_THRESHOLD})")
    parser.add_argument("--dedup-window", type=int, default=DEFAULT_DEDUP_WINDOW_HOURS,
                       help=f"Dedup time window in hours (default: {DEFAULT_DEDUP_WINDOW_HOURS})")
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH,
                       help=f"Dedup database path (default: {DEFAULT_DB_PATH})")

    # Filter parameters
    parser.add_argument("--min-score", type=int, default=DEFAULT_MIN_SCORE,
                       help=f"Minimum score 0-100 (default: {DEFAULT_MIN_SCORE})")
    parser.add_argument("--only-urgent", action="store_true",
                       help="Only urgent hotspots (urgency=Urgent)")

    # Feishu push parameters
    parser.add_argument("--no-push", action="store_true",
                       help="Don't push to Feishu, only save JSON")
    parser.add_argument("--simple-mode", action="store_true",
                       help="Use simple card mode for push")
    parser.add_argument("--max-push", type=int, default=DEFAULT_MAX_PUSH_COUNT,
                       help=f"Max push count (default: {DEFAULT_MAX_PUSH_COUNT})")
    parser.add_argument("--title", default="🚀 Crypto Market Hotspots",
                       help="Feishu card title")
    
    # Content optimization parameters
    parser.add_argument("--no-optimize", action="store_true",
                       help="Skip GPT content optimization before push")

    args = parser.parse_args()

    # ====================================================================
    # Execution with retry logic
    # ====================================================================
    def run_with_timeout():
        """Execute main logic, may raise timeout exception"""
        signal.signal(signal.SIGALRM, timeout_handler)
        signal.alarm(GLOBAL_TIMEOUT)
        
        try:
            print("=" * 70)
            print("🚀 Crypto Hotspot Discovery")
            print("=" * 70)
            print(f"⏰ Time Window: Past {args.hours} hours")
            print(f"🔍 Focus Area: {args.focus}")
            print(f"🌐 Web Search: Max {args.max_results} results")
            print(f"📄 Output File: {args.output}")
            print(f"📝 Preset Mode: {'Enabled (' + args.preset_id + ')' if args.use_preset else 'Disabled (full prompt)'}")
            print(f"🔄 Dedup: {'Disabled' if args.no_dedup else 'Enabled'}")
            print(f"📨 Feishu Push: {'Disabled' if args.no_push else 'Enabled'}")
            if not args.no_push:
                print(f"   Push Mode: {'Simple' if args.simple_mode else 'Detailed'}")
                print(f"   Min Score: {args.min_score}")
                print(f"   Max Push: {args.max_push}")
                if args.only_urgent:
                    print(f"   Filter: Urgent only")
            print("=" * 70)

            # Initialize dedup manager
            dedup_manager = DedupManager(
                db_path=args.db_path,
                similarity_threshold=args.similarity,
                dedup_window_hours=args.dedup_window
            )

            # Get API Key
            api_key = get_api_key()

            # Build prompt (preset or full)
            if args.use_preset:
                print(f"\n📝 Using preset: {args.preset_id}")
                full_prompt = build_preset_prompt(args.preset_id, args.focus, args.hours)
                print("✅ Preset prompt ready")
            else:
                print("\n📖 Loading prompt template...")
                prompt_template = load_prompt_template()
                full_prompt = build_full_prompt(prompt_template, args.focus, args.hours)
                print("✅ Full prompt ready")

            # Discover hotspots
            result = discover_hotspots(
                api_key=api_key,
                prompt=full_prompt,
                max_results=args.max_results,
                timeout=args.timeout,
                debug=args.debug
            )

            if not result or "hotspot_list" not in result:
                raise Exception("Failed to discover hotspots")

            hotspots = result.get("hotspot_list", [])
            if not hotspots:
                print("⚠️  No hotspots found")
                return True

            # Dedup processing
            if args.no_dedup:
                new_hotspots = hotspots
                duplicate_hotspots = []
                print(f"\n📋 Dedup disabled, outputting all {len(hotspots)} hotspots")
            else:
                print(f"\n🔄 Processing deduplication...")
                new_hotspots, duplicate_hotspots = dedup_manager.filter_duplicates(hotspots)

                print(f"   Found: {len(hotspots)}")
                print(f"   Duplicates: {len(duplicate_hotspots)}")
                print(f"   New: {len(new_hotspots)}")

                if duplicate_hotspots:
                    print(f"\n⏭️  Skipped duplicates:")
                    for dup in duplicate_hotspots:
                        topic = dup['hotspot'].get('topic', 'N/A')[:40]
                        reason = dup['reason']
                        print(f"   • {topic}...")
                        print(f"     Reason: {reason}")

            if not new_hotspots:
                print("\n⚠️  All hotspots are duplicates, no new output")
                return True

            # Filter hotspots
            hotspots_to_output = filter_hotspots_by_criteria(
                new_hotspots,
                min_score=args.min_score,
                only_urgent=args.only_urgent
            )

            # Update result
            result["hotspot_list"] = new_hotspots
            result["dedup_info"] = {
                "original_count": len(hotspots),
                "duplicate_count": len(duplicate_hotspots),
                "new_count": len(new_hotspots),
                "dedup_enabled": not args.no_dedup
            }

            # Save result
            save_result(result, args.output)

            # Print summary
            print_summary(result)

            # Feishu push
            if not args.no_push:
                print("\n" + "=" * 70)
                print("📨 Feishu Push")
                print("=" * 70)

                # Filter hotspots for push
                hotspots_to_push = filter_hotspots_by_criteria(
                    new_hotspots,
                    min_score=args.min_score,
                    only_urgent=args.only_urgent
                )

                if not hotspots_to_push:
                    print("⚠️  No hotspots meet push criteria")
                    print(f"   (Min score: {args.min_score}, Urgent only: {args.only_urgent})")
                else:
                    print(f"📋 Hotspots to push: {len(hotspots_to_push)}")

                    # Optimize content with GPT before push
                    if not args.no_optimize:
                        hotspots_to_push = optimize_hotspots(
                            api_key=api_key,
                            hotspots=hotspots_to_push,
                            debug=args.debug
                        )

                    try:
                        # Initialize Feishu bot
                        bot = FeishuBot()

                        # Push hotspots
                        push_result = bot.push_hotspots(
                            hotspots=hotspots_to_push,
                            max_count=args.max_push,
                            sort_by_score=True,
                            simple_mode=args.simple_mode,
                            title=args.title
                        )

                        # Check push result
                        if push_result.get("code") == 0:
                            print("✅ Feishu push successful!")
                        else:
                            print(f"❌ Feishu push failed: {push_result.get('msg', 'Unknown error')}")

                    except ValueError as e:
                        print(f"❌ Feishu config error: {str(e)}")
                    except Exception as e:
                        print(f"❌ Feishu push error: {str(e)}")
                        if args.debug:
                            import traceback
                            traceback.print_exc()

            print("\n✅ Task completed!")
            return True
            
        finally:
            # Cancel timeout signal
            signal.alarm(0)

    # ====================================================================
    # Main execution loop (with retry)
    # ====================================================================
    print(f"⏱️  Global Timeout: {GLOBAL_TIMEOUT}s ({GLOBAL_TIMEOUT//60} min)")
    print(f"🔄 Max Retries: {MAX_RETRIES}\n")

    for attempt in range(MAX_RETRIES + 1):
        try:
            if attempt > 0:
                print("\n" + "=" * 70)
                print(f"🔄 Retry attempt {attempt}...")
                print("=" * 70 + "\n")
            
            run_with_timeout()
            break
            
        except ProgramTimeoutError as e:
            print(f"\n❌ {str(e)}", file=sys.stderr)
            if attempt < MAX_RETRIES:
                print(f"⏳ Retrying in 3 seconds (attempt {attempt + 1})...", file=sys.stderr)
                import time
                time.sleep(3)
            else:
                print("❌ Max retries reached, task failed", file=sys.stderr)
                sys.exit(124)
                
        except KeyboardInterrupt:
            print("\n\n⚠️  User interrupted", file=sys.stderr)
            sys.exit(130)
            
        except Exception as e:
            print(f"\n❌ Error: {str(e)}", file=sys.stderr)
            if attempt < MAX_RETRIES:
                print(f"⏳ Retrying in 3 seconds (attempt {attempt + 1})...", file=sys.stderr)
                import time
                time.sleep(3)
            else:
                print("❌ Max retries reached, task failed", file=sys.stderr)
                import traceback
                traceback.print_exc()
                sys.exit(1)


if __name__ == "__main__":
    main()

