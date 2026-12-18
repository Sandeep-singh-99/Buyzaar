from shared.observability import install
from fastapi import FastAPI
from app.inventory import router as inventory_router
from fastapi.middleware.cors import CORSMiddleware
from app.model.product import Product, ProductImage, TrendingProduct
from app.route.product_route import router as product_route
from app.db.database import engine, Base

app = FastAPI(
    title="Product Service API",
    docs_url="/api/products/docs",
    redoc_url="/api/products/redoc",
    openapi_url="/api/products/openapi.json"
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

app.include_router(inventory_router)
app.include_router(product_route, prefix="/api/products", tags=["products"])

@app.get("/")
async def root():
    return {"message": "Hello World"}

@app.get("/health", tags=["health"])
def health_check():
    return {"status": "healthy"}

install(app, "product-service")
