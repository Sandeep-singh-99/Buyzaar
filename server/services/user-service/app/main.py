from shared.observability import install
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from app.api.route import router as user_router
from app.db.database import engine, Base
from app.models.user import User
load_dotenv()


app = FastAPI(
    title="User Service API",
    # Tell FastAPI to host docs under the /users route
    docs_url="/auth/docs",
    redoc_url="/auth/redoc",
    openapi_url="/auth/openapi.json"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins="http://localhost:5173",
    allow_credentials=True,
    expose_headers=["X-Request-ID"],
    allow_methods=["*"],
    allow_headers=["*"]
)

@app.on_event("startup")
async def on_startup():
    print("Creating database tables...")
    Base.metadata.create_all(bind=engine)

app.include_router(user_router, prefix="/auth", tags=["auth"])

@app.get("/", tags=["root"])
def read_root():
    return {"Hello": "World"}

@app.get("/health", tags=["health"])
def health_check():
    return {"status": "healthy"}

install(app, "user-service")
