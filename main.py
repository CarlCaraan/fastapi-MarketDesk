from fastapi import FastAPI

APP_VERSION = "0.1.0"

app = FastAPI(title="Market Desk API", version=APP_VERSION)


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "marketdesk-api"}
