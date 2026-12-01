
import time
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

from fastapi import (
    Cookie,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response
)
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import (
    request_validation_exception_handler
)
from pydantic import BaseModel, Field, model_validator

from app.translator import (
    TranslationInferenceError,
    TranslationModelUnavailable,
    get_model_readiness,
    translate_text,
)
from app.translation_memory import find_approved_correction

from app.auth import (
    verify_password,
    DUMMY_LOGIN_PASSWORD_HASH,
    LoginAttemptLimiter,
    ANONYMOUS_OWNER_COOKIE_NAME,
    ANONYMOUS_OWNER_COOKIE_HTTPONLY,
    ANONYMOUS_OWNER_COOKIE_SAMESITE,
    ANONYMOUS_OWNER_COOKIE_PATH,
    ANONYMOUS_OWNER_DURATION_SECONDS,
    SESSION_COOKIE_NAME,
    SESSION_COOKIE_HTTPONLY,
    SESSION_COOKIE_SAMESITE,
    SESSION_COOKIE_PATH,
    SESSION_COOKIE_SECURE,
    SESSION_DURATION_SECONDS
)

from app.database import (
    initialize_database,
    save_translation,
    get_translation_history,
    get_translation,
    delete_translation,
    save_feedback,
    get_feedback,
    get_feedback_count,
    get_feedback_by_id,
    update_feedback_status,
    get_review_statistics,
    get_database_statistics,
    get_reviewer_by_username,
    get_reviewer_by_id,
    create_reviewer_session,
    get_reviewer_session,
    revoke_reviewer_session,
    cleanup_expired_sessions,
    create_anonymous_owner,
    get_anonymous_owner,
    clear_anonymous_owner,
    cleanup_expired_anonymous_owners
)


# ==========================================
# APPLICATION PATHS
# ==========================================

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"


# ==========================================
# APPLICATION LIFESPAN
# ==========================================

@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    cleanup_expired_sessions()
    cleanup_expired_anonymous_owners()
    yield


# ==========================================
# FASTAPI APPLICATION
# ==========================================

app = FastAPI(
    title="Southern Virac Translator",
    description="Southern Virac to English Translation API",
    version="1.0.0",
    max_body_size=64 * 1024,
    lifespan=lifespan
)

login_attempt_limiter = LoginAttemptLimiter()

app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR)),
    name="static"
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    started_ns = time.perf_counter_ns()
    response = await call_next(request)
    response.headers["X-API-Response-Time-ms"] = (
        f"{(time.perf_counter_ns() - started_ns) / 1_000_000:.2f}"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=()"
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'self'; object-src 'none'; "
        "frame-ancestors 'none'; form-action 'self'; connect-src 'self'; "
        "img-src 'self' data:; style-src 'self'; script-src 'self'"
    )
    if request.url.scheme.lower() == "https":
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
    return response


# ==========================================
# REQUEST SCHEMAS
# ==========================================

class TranslationRequest(BaseModel):
    source_text: str | None = Field(
        default=None,
        min_length=1,
        max_length=1000,
    )
    source_lang: str | None = Field(default=None, min_length=1, max_length=32)
    target_lang: str | None = Field(default=None, min_length=1, max_length=32)
    text: str | None = Field(
        default=None,
        min_length=1,
        max_length=1000,
    )
    source_language: str | None = Field(
        default=None,
        min_length=1,
        max_length=32,
    )
    target_language: str | None = Field(
        default=None,
        min_length=1,
        max_length=32,
    )

    @model_validator(mode="after")
    def reject_conflicting_legacy_fields(self):
        if self.source_text is None and self.text is None:
            raise ValueError("source_text or text is required.")
        if (
            self.source_text is not None
            and self.text is not None
            and self.source_text != self.text
        ):
            raise ValueError("source_text and text must match when both are supplied.")

        source_values = {
            "Southern Virac": "southern_virac",
            "southern_virac": "southern_virac",
        }
        target_values = {
            "English": "eng_Latn",
            "eng_Latn": "eng_Latn",
        }
        if (
            self.source_lang is not None
            and self.source_language is not None
            and source_values.get(self.source_lang, self.source_lang)
            != source_values.get(self.source_language, self.source_language)
        ):
            raise ValueError(
                "source_lang and source_language conflict."
            )
        if (
            self.target_lang is not None
            and self.target_language is not None
            and target_values.get(self.target_lang, self.target_lang)
            != target_values.get(self.target_language, self.target_language)
        ):
            raise ValueError(
                "target_lang and target_language conflict."
            )
        return self

    def resolved_values(self) -> tuple[str, str, str]:
        text = self.source_text if self.source_text is not None else self.text
        source = self.source_lang or self.source_language or "southern_virac"
        target = self.target_lang or self.target_language or "eng_Latn"
        if text is None:
            raise ValueError("source_text or text is required.")
        return text, source, target


class FeedbackRequest(BaseModel):
    translation_id: int = Field(gt=0)
    rating: Literal["helpful", "needs_improvement"]
    corrected_translation: str | None = Field(
        default=None,
        max_length=2000
    )


class FeedbackReviewRequest(BaseModel):
    review_status: Literal["approved", "rejected"]


class ReviewerLoginRequest(BaseModel):
    username: str = Field(
        min_length=3,
        max_length=64
    )
    password: str = Field(
        min_length=1,
        max_length=128
    )


class ReviewerPublicResponse(BaseModel):
    id: int
    username: str
    full_name: str
    is_active: bool


# ==========================================
# LOGIN VALIDATION ERROR PROTECTION
# ==========================================

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError
):
    if (
        request.url.path == "/api/v1/auth/login"
        or request.url.path.startswith("/api/v1/feedback")
    ):

        safe_errors = [
            {
                "type": error["type"],
                "loc": list(error["loc"]),
                "msg": error["msg"]
            }
            for error in exc.errors()
        ]

        return JSONResponse(
            status_code=422,
            content={"detail": safe_errors},
            headers={"Cache-Control": "no-store"}
        )

    return await request_validation_exception_handler(
        request,
        exc
    )


def require_same_origin(request: Request):
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    source = origin if origin is not None else referer

    try:
        parsed_source = urlsplit(source or "")
        parsed_source.port
    except ValueError:
        parsed_source = None

    valid_source = (
        parsed_source is not None
        and parsed_source.scheme.lower() in ("http", "https")
        and bool(parsed_source.netloc)
        and parsed_source.username is None
        and parsed_source.password is None
        and parsed_source.scheme.lower() == request.url.scheme.lower()
        and parsed_source.netloc.lower() == request.url.netloc.lower()
    )

    if origin is not None:
        valid_source = (
            valid_source
            and parsed_source.path in ("", "/")
            and not parsed_source.query
            and not parsed_source.fragment
        )

    if not valid_source:
        raise HTTPException(
            status_code=403,
            detail="Cross-origin request rejected.",
            headers={"Cache-Control": "no-store"}
        )


def require_authenticated_reviewer(
    response: Response,
    session_token: str | None = Cookie(
        default=None,
        alias=SESSION_COOKIE_NAME
    )
) -> ReviewerPublicResponse:
    response.headers["Cache-Control"] = "no-store"
    session = (
        get_reviewer_session(session_token)
        if session_token is not None
        else None
    )

    if session is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"Cache-Control": "no-store"}
        )

    return ReviewerPublicResponse(
        id=session["reviewer_id"],
        username=session["username"],
        full_name=session["full_name"],
        is_active=bool(session["is_active"])
    )


# ==========================================
# HOME ENDPOINT
# ==========================================

@app.get("/", include_in_schema=False)
def home():
    return FileResponse(
        TEMPLATES_DIR / "index.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/reviewer/login", include_in_schema=False)
def reviewer_login_page():
    return FileResponse(
        TEMPLATES_DIR / "reviewer_login.html",
        headers={"Cache-Control": "no-store"}
    )


@app.get("/reviewer/dashboard", include_in_schema=False)
def reviewer_dashboard(
    response: Response,
    session_token: str | None = Cookie(
        default=None,
        alias=SESSION_COOKIE_NAME
    )
):
    try:
        require_authenticated_reviewer(response, session_token)
    except HTTPException as error:
        if error.status_code != 401:
            raise
        return RedirectResponse(
            "/reviewer/login",
            status_code=303,
            headers={"Cache-Control": "no-store"}
        )

    return FileResponse(
        TEMPLATES_DIR / "reviewer_dashboard.html",
        headers={"Cache-Control": "no-store"}
    )


# ==========================================
# HEALTH ENDPOINT
# ==========================================

@app.get("/api/v1/health")
def health_check():
    readiness = get_model_readiness()
    model_ready = readiness["model_status"] == "ready"
    return {
        "status": "healthy" if model_ready else "not_ready",
        **readiness,
    }


# ==========================================
# REVIEWER LOGIN ENDPOINT
# ==========================================

@app.post(
    "/api/v1/auth/login",
    dependencies=[Depends(require_same_origin)],
    responses={
        401: {
            "description": "Invalid username or password."
        }
    }
)
def reviewer_login(
    request: ReviewerLoginRequest,
    response: Response,
    http_request: Request
):
    username = request.username.strip().lower()
    client = http_request.client
    client_ip = client.host if client is not None else "unknown"
    allowed, retry_after, attempt = login_attempt_limiter.begin_attempt(
        username,
        client_ip
    )

    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please try again later.",
            headers={
                "Cache-Control": "no-store",
                "Retry-After": str(retry_after)
            }
        )

    reviewer = get_reviewer_by_username(username)
    password_hash = (
        reviewer["password_hash"]
        if reviewer is not None
        else DUMMY_LOGIN_PASSWORD_HASH
    )
    password_valid = verify_password(
        request.password,
        password_hash
    )

    if (
        reviewer is None
        or not password_valid
        or not reviewer["is_active"]
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password.",
            headers={"Cache-Control": "no-store"}
        )

    reviewer_info = get_reviewer_by_id(
        reviewer["id"]
    )

    if (
        reviewer_info is None
        or not reviewer_info["is_active"]
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password.",
            headers={"Cache-Control": "no-store"}
        )

    try:
        session_token = create_reviewer_session(
            reviewer["id"]
        )

    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password.",
            headers={"Cache-Control": "no-store"}
        )

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        max_age=SESSION_DURATION_SECONDS,
        httponly=SESSION_COOKIE_HTTPONLY,
        secure=SESSION_COOKIE_SECURE,
        samesite=SESSION_COOKIE_SAMESITE,
        path=SESSION_COOKIE_PATH
    )

    login_attempt_limiter.complete_success(
        username,
        client_ip,
        attempt
    )
    response.headers["Cache-Control"] = "no-store"

    return {
        "message": "Login successful.",
        "reviewer": ReviewerPublicResponse(
            id=reviewer_info["id"],
            username=reviewer_info["username"],
            full_name=reviewer_info["full_name"],
            is_active=bool(reviewer_info["is_active"])
        )
    }


@app.get(
    "/api/v1/auth/me",
    response_model=ReviewerPublicResponse
)
def current_reviewer(
    response: Response,
    reviewer: ReviewerPublicResponse = Depends(
        require_authenticated_reviewer
    )
):
    response.headers["Cache-Control"] = "no-store"
    return reviewer


@app.post(
    "/api/v1/auth/logout",
    status_code=204,
    dependencies=[Depends(require_same_origin)]
)
def reviewer_logout(
    response: Response,
    session_token: str | None = Cookie(
        default=None,
        alias=SESSION_COOKIE_NAME
    )
):
    if session_token is not None:
        revoke_reviewer_session(session_token)

    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path=SESSION_COOKIE_PATH,
        httponly=SESSION_COOKIE_HTTPONLY,
        secure=SESSION_COOKIE_SECURE,
        samesite=SESSION_COOKIE_SAMESITE
    )
    response.status_code = 204
    response.headers["Cache-Control"] = "no-store"
    return response


# ==========================================
# TRANSLATION ENDPOINT
# ==========================================

@app.post(
    "/api/v1/translate",
    dependencies=[Depends(require_same_origin)]
)
def translate(
    request: TranslationRequest,
    response: Response,
    owner_token: str | None = Cookie(
        default=None,
        alias=ANONYMOUS_OWNER_COOKIE_NAME
    )
):
    response.headers["Cache-Control"] = "no-store"

    started_ns = time.perf_counter_ns()
    text, source_lang, target_lang = request.resolved_values()
    text = text.strip()

    if not text:
        raise HTTPException(
            status_code=400,
            detail="Please enter text to translate."
        )

    if source_lang not in ("Southern Virac", "southern_virac") or target_lang not in (
        "English",
        "eng_Latn",
    ):
        raise HTTPException(
            status_code=400,
            detail="Unsupported translation direction."
        )

    correction = find_approved_correction(
        text,
        "Southern Virac",
        "English",
    )
    if correction is None:
        try:
            result = translate_text(text)
        except TranslationModelUnavailable as error:
            raise HTTPException(
                status_code=503,
                detail="The translation model is unavailable.",
                headers={"Cache-Control": "no-store"},
            ) from error
        except TranslationInferenceError as error:
            raise HTTPException(
                status_code=503,
                detail="The translation model could not complete this request.",
                headers={"Cache-Control": "no-store"},
            ) from error
        result["translation_source"] = "model"
    else:
        result = {
            "status": "success",
            "source_text": text,
            "translated_text": correction,
            "source_lang": "southern_virac",
            "target_lang": "eng_Latn",
            "source_language": "Southern Virac",
            "target_language": "English",
            "confidence_score": None,
            "inference_latency_ms": None,
            "confidence_calculation_ms": None,
            "model_load_duration_ms": None,
            "confidence": None,
            "latency_ms": None,
            "model_status": "translation_memory",
            "translation_source": "translation_memory",
        }

    owner = get_anonymous_owner(owner_token)
    if owner is None:
        owner_id, owner_token = create_anonymous_owner()
        response.set_cookie(
            key=ANONYMOUS_OWNER_COOKIE_NAME,
            value=owner_token,
            max_age=ANONYMOUS_OWNER_DURATION_SECONDS,
            httponly=ANONYMOUS_OWNER_COOKIE_HTTPONLY,
            secure=SESSION_COOKIE_SECURE,
            samesite=ANONYMOUS_OWNER_COOKIE_SAMESITE,
            path=ANONYMOUS_OWNER_COOKIE_PATH
        )
    else:
        owner_id = owner["id"]

    result["translation_id"] = save_translation(
        result,
        owner_id
    )
    result["api_response_time_ms"] = round(
        (time.perf_counter_ns() - started_ns) / 1_000_000,
        2,
    )

    return result


# ==========================================
# TRANSLATION HISTORY ENDPOINTS
# ==========================================

@app.get("/api/v1/history")
def history(
    response: Response,
    owner_token: str | None = Cookie(
        default=None,
        alias=ANONYMOUS_OWNER_COOKIE_NAME
    ),
    limit: int = Query(
        default=50,
        ge=1,
        le=100
    )
):
    response.headers["Cache-Control"] = "no-store"
    owner = get_anonymous_owner(owner_token)
    records = (
        get_translation_history(limit, owner["id"])
        if owner is not None
        else []
    )

    return {
        "count": len(records),
        "records": records
    }


@app.get("/api/v1/history/{translation_id}")
def translation_details(
    translation_id: int,
    response: Response,
    owner_token: str | None = Cookie(
        default=None,
        alias=ANONYMOUS_OWNER_COOKIE_NAME
    )
):
    response.headers["Cache-Control"] = "no-store"
    owner = get_anonymous_owner(owner_token)

    record = (
        get_translation(translation_id, owner["id"])
        if owner is not None
        else None
    )

    if (
        record is None
        or record["model_status"] == "mock"
    ):
        raise HTTPException(
            status_code=404,
            detail="Translation not found.",
            headers={"Cache-Control": "no-store"}
        )

    return record


@app.delete(
    "/api/v1/history/{translation_id}",
    dependencies=[Depends(require_same_origin)]
)
def remove_translation(
    translation_id: int,
    response: Response,
    owner_token: str | None = Cookie(
        default=None,
        alias=ANONYMOUS_OWNER_COOKIE_NAME
    )
):
    response.headers["Cache-Control"] = "no-store"
    owner = get_anonymous_owner(owner_token)

    result = (
        delete_translation(translation_id, owner["id"])
        if owner is not None
        else None
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Translation not found.",
            headers={"Cache-Control": "no-store"}
        )

    if result == "retained":
        return {
            "message": (
                "Removed from this browser's history; submitted feedback "
                "is retained for review."
            ),
            "translation_id": translation_id,
            "retained_for_review": True
        }

    return {
        "message": "Translation deleted successfully.",
        "translation_id": translation_id,
        "retained_for_review": False
    }


@app.delete(
    "/api/v1/anonymous-owner",
    status_code=204,
    dependencies=[Depends(require_same_origin)]
)
def clear_browser_history(
    response: Response,
    owner_token: str | None = Cookie(
        default=None,
        alias=ANONYMOUS_OWNER_COOKIE_NAME
    )
):
    owner = get_anonymous_owner(owner_token)
    if owner is not None:
        clear_anonymous_owner(owner["id"])

    response.delete_cookie(
        key=ANONYMOUS_OWNER_COOKIE_NAME,
        path=ANONYMOUS_OWNER_COOKIE_PATH,
        httponly=ANONYMOUS_OWNER_COOKIE_HTTPONLY,
        secure=SESSION_COOKIE_SECURE,
        samesite=ANONYMOUS_OWNER_COOKIE_SAMESITE
    )
    response.status_code = 204
    response.headers["Cache-Control"] = "no-store"
    return response


# ==========================================
# FEEDBACK SUBMISSION ENDPOINT
# ==========================================

@app.post(
    "/api/v1/feedback",
    status_code=201,
    dependencies=[Depends(require_same_origin)]
)
def submit_feedback(
    request: FeedbackRequest,
    response: Response,
    owner_token: str | None = Cookie(
        default=None,
        alias=ANONYMOUS_OWNER_COOKIE_NAME
    )
):
    response.headers["Cache-Control"] = "no-store"
    owner = get_anonymous_owner(owner_token)
    if owner is None:
        raise HTTPException(
            status_code=404,
            detail="Translation not found.",
            headers={"Cache-Control": "no-store"}
        )

    correction = request.corrected_translation

    if correction is not None:
        correction = correction.strip() or None

    if request.rating == "helpful":
        correction = None

    try:
        feedback_id = save_feedback(
            translation_id=request.translation_id,
            rating=request.rating,
            corrected_translation=correction,
            owner_id=owner["id"]
        )

    except ValueError as error:
        status_code = (
            404
            if str(error) == "Translation not found."
            else 400
        )
        raise HTTPException(
            status_code=status_code,
            detail=str(error),
            headers={"Cache-Control": "no-store"}
        )

    return {
        "message": "Feedback submitted successfully.",
        "feedback_id": feedback_id,
        "review_status": "pending"
    }


# ==========================================
# FEEDBACK RETRIEVAL ENDPOINTS
# ==========================================

@app.get(
    "/api/v1/feedback",
    dependencies=[Depends(require_authenticated_reviewer)]
)
def feedback_records(
    limit: int = Query(
        default=50,
        ge=1,
        le=100
    ),
    offset: int = Query(default=0, ge=0),
    review_status: Literal[
        "pending",
        "approved",
        "rejected"
    ] | None = Query(default=None)
):
    records = get_feedback(
        limit=limit,
        review_status=review_status,
        offset=offset
    )

    return {
        "count": len(records),
        "total_count": get_feedback_count(review_status),
        "limit": limit,
        "offset": offset,
        "records": records
    }


@app.get(
    "/api/v1/feedback/review-statistics",
    dependencies=[Depends(require_authenticated_reviewer)]
)
def feedback_review_statistics():
    return get_review_statistics()


@app.get(
    "/api/v1/feedback/{feedback_id}",
    dependencies=[Depends(require_authenticated_reviewer)]
)
def feedback_details(feedback_id: int):
    record = get_feedback_by_id(feedback_id)

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Feedback not found.",
            headers={"Cache-Control": "no-store"}
        )

    return record


# ==========================================
# FEEDBACK REVIEW ENDPOINT
# ==========================================

@app.patch(
    "/api/v1/feedback/{feedback_id}/review",
    dependencies=[Depends(require_same_origin)]
)
def review_feedback(
    feedback_id: int,
    request: FeedbackReviewRequest,
    reviewer: ReviewerPublicResponse = Depends(
        require_authenticated_reviewer
    )
):
    try:
        updated = update_feedback_status(
            feedback_id,
            request.review_status,
            reviewer.id
        )

    except ValueError as error:

        message = str(error)

        if message == "Feedback not found.":
            status_code = 404

        elif message == "Feedback has already been reviewed.":
            status_code = 409

        elif message == "Reviewer is unavailable.":
            status_code = 401
            message = "Authentication required."

        else:
            status_code = 400

        raise HTTPException(
            status_code=status_code,
            detail=message,
            headers={"Cache-Control": "no-store"}
        )

    if not updated:
        raise HTTPException(
            status_code=409,
            detail="Feedback review could not be completed.",
            headers={"Cache-Control": "no-store"}
        )

    return {
        "message": "Feedback reviewed successfully.",
        "feedback_id": feedback_id,
        "review_status": request.review_status
    }


# ==========================================
# DATABASE STATISTICS ENDPOINT
# ==========================================

@app.get("/api/v1/statistics")
def statistics():

    return get_database_statistics()
