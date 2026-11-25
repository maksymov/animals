from fastapi import FastAPI

app = FastAPI(title="Animals Backend")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "animals-backend"}


@app.get("/")
async def root():
    return {"message": "Animals backend is running"}

# GitHub Actions deployment test: 2026-11-25
