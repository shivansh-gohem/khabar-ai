# Khabar AI 🎙️

> **"Aapke gaon ki awaaz, roz subah 9 baje."**

A hyperlocal voice news agent for Telegram. Send your pincode once — every morning at 9am, receive a 60-second voice note of the top 5 news stories from your exact district, in Hindi, completely free.

---

## Quick Start (Local Development)

### Prerequisites

- Python 3.12+
- Docker & Docker Compose
- A Telegram Bot token from [@BotFather](https://t.me/BotFather)
- A Google AI Studio API key from [aistudio.google.com](https://aistudio.google.com)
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
GEMINI_API_KEY=your-google-ai-studio-key
DATABASE_URL=postgresql+asyncpg://khabar:khabar_secret@localhost:5432/khabar_db
APP_URL=https://your-ngrok-url.ngrok-free.app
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

## Kubernetes Deployment

```bash
# Build image
docker build -t khabar-ai:latest .

# For Kind cluster
kind load docker-image khabar-ai:latest

# Apply manifests
kubectl apply -f k8s/secrets.yaml      # Edit with real values first!
kubectl apply -f k8s/configmap.yaml
kubectl apply -f k8s/postgres.yaml
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml
```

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
  │  8:30 AM IST     │──▶ LangChain Agent (agent.py)
  │                  │    ├── Tool: search_local_news()
  │                  │    ├── Tool: verify_hyperlocal()
  │                  │    ├── Tool: write_hinglish_script()
  │                  │    ├── Tool: fallback_state_news()
  │                  │    └── edge-tts → .ogg (voice.py)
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

## Project Structure

```
khabar-ai/
├── main.py              # FastAPI app, webhook, state machine
├── database.py          # SQLAlchemy async models
├── agent.py             # LangChain tool-calling agent
├── scheduler.py         # APScheduler (8:30 cache, 9:00 deliver)
├── voice.py             # Edge TTS → OGG OPUS generation
├── config.py            # Pydantic settings
├── requirements.txt     # Python dependencies
├── Dockerfile           # Python 3.12-slim + ffmpeg
├── docker-compose.yml   # Full-stack local dev
├── .env.example         # Environment template
└── k8s/
    ├── secrets.yaml     # API keys (edit before apply!)
    ├── configmap.yaml   # Non-secret configuration
    ├── postgres.yaml    # PostgreSQL + PVC
    ├── deployment.yaml  # App deployment
    └── service.yaml     # LoadBalancer service
```

---

## Tech Stack — 100% Free

| Layer | Technology | Cost |
|-------|-----------|------|
| Web Framework | FastAPI (Python) | Free |
| Telegram | python-telegram-bot | Free |
| Database | PostgreSQL / Neon.tech | Free tier |
| ORM | SQLAlchemy + asyncpg | Free |
| AI Brain | LangChain + Gemini 1.5 Flash | Free (1M tokens/day) |
| News Source | Google News RSS + DuckDuckGo | Free, no key |
| Pincode | api.postalpincode.in | Free, no key |
| Voice | edge-tts (Microsoft Neural) | Free, no key |
| Scheduler | APScheduler | Free |
| Container | Docker + Kubernetes | Free |

---

## Team

- **Shivansh Sahu** • **Ayush Tiwari** • **Nikhil Mahore**
- Jabalpur Engineering College, 2025

---

*Khabar AI — Aapke gaon ki awaaz. Roz subah 9 baje.* 🎙️
