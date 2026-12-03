from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routes.internal import router as internal_router
from app.routes.notification import router


app = FastAPI(
    title="Student Notification Service",
    version="1.0.0",
)


origins = [
    origin.strip()
    for origin in settings.cors_origins.split(",")
    if origin.strip()
]


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


app.include_router(router)
app.include_router(internal_router)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "student-notification-service",
    }