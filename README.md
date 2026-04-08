# Khabar AI 🎙️

> **"Aapke gaon ki awaaz, roz subah 9 baje."**

A hyperlocal voice news agent for Telegram. Send your pincode once — every morning at 9am, receive a 2-minute Hinglish voice note of the top news stories and weather from your exact district, completely free.

---

## Quick Start (Local Development)

### Prerequisites

- Python 3.12+
- Docker & Docker Compose
- A Telegram Bot token from [@BotFather](https://t.me/BotFather)
- A Groq API key from [console.groq.com](https://console.groq.com) (free tier)
- [ngrok](https://ngrok.com) for webhook tunneling

### 1. Clone & Configure

```bash
git clone https://github.com/your-username/khabar-ai.git
cd khabar-ai
cp .env.example .env
```

Edit `.env` with your credentials:

```env
TELEGRAM_TOKEN=your-telegram-bot-token
GROQ_API_KEY=gsk_your-groq-api-key-here
DATABASE_URL=postgresql+asyncpg://khabar:khabar_secret@localhost:5432/khabar_db
APP_URL=https://your-ngrok-url.ngrok-free.app
AUDIO_DIR=/tmp/khabar_audio
TTS_VOICE=hi-IN-MadhurNeural
```

### 2. Start PostgreSQL

```bash
docker compose up -d postgres
```

### 3. Install Dependencies

```bash
python -m venv .venv
source .venv/bin/activate   # Linux/Mac
pip install -r requirements.txt
```

### 4. Start ngrok

```bash
ngrok http 8000
```

Copy the `https://` URL and set it as `APP_URL` in `.env`.

### 5. Run the Server

```bash
uvicorn main:app --reload --port 8000
```

### 6. Test

Open Telegram → search for your bot → send `/start`.

---

## Docker Compose (Full Stack)

```bash
docker compose up --build
```

This starts both PostgreSQL and the Khabar AI app.

---

## Architecture

```
USER (Telegram)
     │
     │ message
     ▼
TELEGRAM API
     │
     │ webhook POST /webhook
     ▼
┌─────────────────────────────────┐
│  FASTAPI SERVER (main.py)       │
│  ├── State machine (database)   │
│  ├── Pincode lookup API         │
│  └── Command routing            │
└──────────┬──────────────────────┘
           │
  ┌────────┴────────┐
  │  APScheduler     │
  │  (scheduler.py)  │
  │                  │
  │  8:30 AM IST     │──▶ News Pipeline (agent.py)
  │                  │    ├── fetch_news_for_city()
  │                  │    │    ├── OR searches
  │                  │    │    └── Content Filter
  │                  │    ├── fetch_weather()
  │                  │    ├── Groq LLM Script Gen (Llama 3.3 70B)
  │                  │    └── edge-tts → .mp3 (voice.py)
  │                  │
  │  9:00 AM IST     │──▶ asyncio.gather → deliver to ALL users
  └──────────────────┘
           │
           ▼
     POSTGRESQL (database.py)
     ├── users
     ├── delivery_log
     └── city_cache
```

---

## API Endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/health` | None | Health check — returns `{"status": "ok"}` |
| `POST` | `/webhook` | Telegram | Receives Telegram updates |
| `POST` | `/admin/generate-caches` | None* | Manually trigger cache generation for all cities |
| `POST` | `/admin/deliver` | None* | Manually trigger delivery to all users |

_*Admin endpoints are unauthenticated in this demo build. Add auth before production._

---

## Bot Commands

| Command | Description |
|---------|-------------|
| `/start` | Start registration flow |
| `NEWS` or `KHABAR` | Get today's news immediately |
| `STOP` or `BAND` | Unsubscribe from daily delivery |
| `HELP` or `MADAD` | Show available commands |

---

## Tech Stack — Modern & Lightweight

| Layer | Technology |
|-------|-----------|
| **Web Framework** | FastAPI (Python 3.12) |
| **Telegram API** | python-telegram-bot |
| **Database** | PostgreSQL + asyncpg + SQLAlchemy 2.0 |
| **AI LLM** | Groq (free) — `llama-3.3-70b-versatile` |
| **News Sources** | Google News RSS + DuckDuckGo |
| **Weather** | wttr.in |
| **Pincode Lookup**| api.postalpincode.in |
| **Voice TTS** | edge-tts (Microsoft Neural MP3) |
| **Scheduler** | APScheduler |
| **Deployment** | Docker Compose + Kubernetes Manifests |

---

## Team

- **Shivansh Sahu** • **Ayush Tiwari** • **Nikhil Mahore**
- Jabalpur Engineering College, 2025

---

*Khabar AI — Aapke gaon ki awaaz. Roz subah 9 baje.* 🎙️
