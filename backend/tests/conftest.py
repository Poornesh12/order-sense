import os

# Point the app at the test database before anything imports settings.
os.environ["APP_ENV"] = "test"
if os.environ.get("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ.pop("DATABASE_READ_URL", None)
os.environ.setdefault("JWT_SECRET", "test-secret-0123456789abcdef0123456789")
# Tests never reach a real model or download an embedding model; they inject fakes where needed.
os.environ["GEMINI_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["LLM_PROVIDER"] = "gemini"
os.environ["EMBEDDING_PROVIDER"] = "gemini"

# bcrypt cost 12 is right for production and far too slow for hundreds of test users.
import app.core.security as _security

_security.BCRYPT_ROUNDS = 4
