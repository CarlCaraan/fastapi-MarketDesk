from fastapi import FastAPI

app = FastAPI(title="Market Desk API")


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "marketdesk-api"}
