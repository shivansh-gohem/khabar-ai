import pytest
from llm.deduper import assemble_broadcast

def test_exact_duplicate_is_rejected():
    # Exact same headlines
    broadcast_json = {
        "categories": [
            {
                "category_name": "AI Breakthroughs",
                "category_emoji": "🤖",
                "news_items": [
                    {"headline": "OpenAI releases new model", "news_summary": "It is very good."},
                    {"headline": "OpenAI releases new model", "news_summary": "It is excellent."},
                ]
            }
        ]
    }
    
    script = assemble_broadcast(broadcast_json)
    
    # Should only appear once
    assert script.count("OpenAI releases new model") == 1

def test_semantic_paraphrase_is_rejected():
    # Different words, same meaning
    broadcast_json = {
        "categories": [
            {
                "category_name": "Tech Biz",
                "category_emoji": "💼",
                "news_items": [
                    {"headline": "OpenAI releases GPT-5", "news_summary": "The new model is here."},
                    {"headline": "Sam Altman's company launches new model", "news_summary": "GPT-5 has been officially released."},
                ]
            }
        ]
    }
    
    script = assemble_broadcast(broadcast_json)
    
    # One of them should be filtered out
    assert ("OpenAI releases GPT-5" in script) != ("Sam Altman's company launches new model" in script)

def test_different_stories_both_pass():
    # Different stories should both pass
    broadcast_json = {
        "categories": [
            {
                "category_name": "Global Tech Policy",
                "category_emoji": "🌐",
                "news_items": [
                    {"headline": "EU passes new AI Act", "news_summary": "Strict regulations ahead."},
                    {"headline": "Nvidia announces new GPU", "news_summary": "Faster training times."},
                ]
            }
        ]
    }
    
    script = assemble_broadcast(broadcast_json)
    
    # Both should appear
    assert "EU passes new AI Act" in script
    assert "Nvidia announces new GPU" in script

def test_empty_input_returns_empty():
    # Empty JSON or categories
    script = assemble_broadcast({})
    assert script.strip() == ""

    script2 = assemble_broadcast({"categories": []})
    assert script2.strip() == ""

def test_single_story_always_passes():
    # Single story should always pass
    broadcast_json = {
        "categories": [
            {
                "category_name": "Robotics",
                "category_emoji": "🤖",
                "news_items": [
                    {"headline": "Boston Dynamics Atlas backflips again", "news_summary": "Incredible agility."}
                ]
            }
        ]
    }
    script = assemble_broadcast(broadcast_json)
    assert "Boston Dynamics Atlas backflips again" in script

def test_order_preserving():
    # Verify order is preserved
    broadcast_json = {
        "categories": [
            {
                "category_name": "Category A",
                "category_emoji": "A",
                "news_items": [
                    {"headline": "Apple releases new iPhone", "news_summary": "Summary 1"},
                    {"headline": "US election results announced", "news_summary": "Summary 2"}
                ]
            },
            {
                "category_name": "Category B",
                "category_emoji": "B",
                "news_items": [
                    {"headline": "Local team wins championship", "news_summary": "Summary 3"}
                ]
            }
        ]
    }
    script = assemble_broadcast(broadcast_json)
    
    pos1 = script.find("Apple releases new iPhone")
    pos2 = script.find("US election results announced")
    pos3 = script.find("Local team wins championship")
    
    assert pos1 != -1 and pos2 != -1 and pos3 != -1
    assert pos1 < pos2
    assert pos2 < pos3
