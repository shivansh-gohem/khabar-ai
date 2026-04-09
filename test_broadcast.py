"""Quick test — verify agent.py and news_fetcher.py import correctly + test JSON assembler."""

import sys
import json

# Test 1: Import check
try:
    from agent import _assemble_broadcast, _try_parse_json, _build_detailed_fallback
    print("✅ agent.py imports OK")
except Exception as e:
    print(f"❌ agent.py import failed: {e}")
    sys.exit(1)

try:
    from news_fetcher import fetch_all_news, fetch_national_news, fetch_international_news, fetch_sports_news
    print("✅ news_fetcher.py imports OK")
except Exception as e:
    print(f"❌ news_fetcher.py import failed: {e}")
    sys.exit(1)

# Test 2: JSON assembler
sample_json = {
    "broadcast_intro": "Namaskar, aap sun rahe hain aaj ki sabse badi khabrein, chaliye shuru karte hain.",
    "categories": [
        {
            "category_name": "Geopolitics",
            "category_intro": "Sabse pehle nazar daalte hain bhuraajneeti par.",
            "news_items": [
                {"id": 1, "text": "PM Modi ne America ke saath naya defense agreement sign kiya. Yeh samjhauta dono deshon ke beech military cooperation ko mazboot karega."},
            ]
        },
        {
            "category_name": "National",
            "category_intro": "Ab baat karte hain desh ki khabron ki.",
            "news_items": [
                {"id": 1, "text": "Supreme Court ne ek ahem faisla sunaate hue kaha ki privacy har nagrik ka maulik adhikaar hai."},
                {"id": 2, "text": "Petrol diesel ke daam mein aaj se 2 rupaye ki kami ki gayi hai. Sarkar ne excise duty mein katauti ka ailaan kiya."},
            ]
        },
        {
            "category_name": "International",
            "category_intro": "Antarrashtriya star par kya hua, dekhte hain.",
            "news_items": []
        },
        {
            "category_name": "Sports",
            "category_intro": "Aur aakhir mein khel jagat se badi khabrein.",
            "news_items": [
                {"id": 1, "text": "Team India ne T20 series mein Australia ko 3-0 se hara diya. Virat Kohli ne shandar century lagayi."},
            ]
        }
    ],
    "broadcast_outro": "Ye thi aaj ki sabse badi khabrein. Kal phir milenge, dhanyawad."
}

script = _assemble_broadcast(sample_json)
print(f"\n✅ Assembled broadcast: {len(script.split())} words")
print(f"Preview: {script[:300]}...")

# Test 3: JSON parser robustness
raw_with_fences = "```json\n" + json.dumps(sample_json) + "\n```"
parsed = _try_parse_json(raw_with_fences)
assert parsed is not None, "Failed to parse JSON with markdown fences"
print("\n✅ JSON parser handles markdown fences correctly")

raw_direct = json.dumps(sample_json)
parsed = _try_parse_json(raw_direct)
assert parsed is not None, "Failed to parse direct JSON"
print("✅ JSON parser handles direct JSON correctly")

# Test 4: Fallback builder
sample_articles = {
    "local": [{"title": "Jabalpur mein naya flyover banega", "description": "MP sarkar ne 200 crore ke flyover ka announcement kiya"}],
    "national": [{"title": "Budget session begins in Parliament", "description": "FM presents union budget today"}],
    "international": [{"title": "US-China trade talks resume", "description": "Both nations agree to reduce tariffs"}],
    "sports": [{"title": "IPL 2026 auction dates announced", "description": "BCCI confirms mega auction in November"}],
}
fallback = _build_detailed_fallback(sample_articles, "Jabalpur", "Madhya Pradesh", "Dhoop, 38°C")
print(f"\n✅ Fallback script: {len(fallback.split())} words")
print(f"Preview: {fallback[:300]}...")

print("\n🎉 All tests PASSED!")
