from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routes.enrollment import router as enrollment_router
from app.routes.internal import router as internal_router

app = FastAPI(
    title="Student Enrollment Service",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in settings.cors_origins.split(",")
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)

app.include_router(enrollment_router)
app.include_router(internal_router)


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "student-enrollment-service",
    }