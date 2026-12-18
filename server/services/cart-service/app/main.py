from shared.observability import install
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.model.cart import Cart
from app.route.cart_route import internal, router as cart_router
from app.db.db import engine, Base


app = FastAPI(
    title="Cart Service API",
    docs_url="/api/carts/docs",
    redoc_url="/api/carts/redoc",
    openapi_url="/api/carts/openapi.json"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    expose_headers=["X-Request-ID"],
    allow_methods=["*"],
    allow_headers=["*"]
)

@app.on_event("startup")
async def on_startup():
    print("Creating database tables...")
    Base.metadata.create_all(bind=engine)

app.include_router(internal)
app.include_router(cart_router, prefix="/api/carts", tags=["cart"])

@app.get("/")
def read_root():
    return {"Hello": "World"}

@app.get("/health", tags=["health"])
def health_check():
    return {"status": "healthy"}

install(app, "cart-service")
