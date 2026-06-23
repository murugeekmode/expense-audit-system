"""
Ollama client wrapper with retry logic.

Every call to the local Ollama server goes through here, so retry/backoff
behavior is defined in exactly one place rather than duplicated across the
vision and reasoning call sites.

Failure modes this guards against:
  - Ollama service briefly unavailable (e.g. still loading a model into memory)
  - Transient connection errors to localhost
  - Model temporarily busy with another request

What this does NOT guard against (by design — these are not transient and
retrying won't help):
  - Model not installed (a retry won't make `ollama pull` happen)
  - Malformed prompts causing consistent errors
  - Out-of-memory errors from a model too large for available VRAM/RAM
  These fail immediately after the first attempt rather than wasting time
  retrying something that will never succeed.
"""

import re
import time
import ollama

from config import OLLAMA_NUM_CTX, OLLAMA_NUM_PREDICT, RETRY_MAX_ATTEMPTS, RETRY_BASE_DELAY_SEC


# Errors worth retrying — transient/connection-related.
RETRYABLE_ERROR_SUBSTRINGS = (
    "connection", "timeout", "timed out", "temporarily unavailable",
    "503", "502", "504", "EOF", "broken pipe", "reset by peer",
)

# Errors NOT worth retrying — retrying these wastes time since they won't
# resolve themselves (e.g. model genuinely isn't pulled, or genuinely OOM).
NON_RETRYABLE_ERROR_SUBSTRINGS = (
    "not found", "no such model", "unknown model architecture",
    "out of memory", "cuda error",
)


class OllamaCallError(Exception):
    """Raised when an Ollama call fails after all retry attempts are exhausted."""
    pass


def _is_retryable(error_text: str) -> bool:
    text = error_text.lower()
    if any(s in text for s in NON_RETRYABLE_ERROR_SUBSTRINGS):
        return False
    if any(s in text for s in RETRYABLE_ERROR_SUBSTRINGS):
        return True
    # Default: unknown errors are treated as retryable, since a transient
    # cause is more likely than not for an unrecognized failure — but capped
    # by RETRY_MAX_ATTEMPTS regardless, so this never hangs indefinitely.
    return True


def _call_with_retry(call_fn, run_logger=None, context: str = ""):
    """Run call_fn() with exponential backoff retry. call_fn takes no args
    and should perform the actual ollama.chat() call, returning its result."""
    last_error = None

    for attempt in range(1, RETRY_MAX_ATTEMPTS + 1):
        try:
            return call_fn()
        except Exception as e:
            last_error = e
            error_text = str(e)

            if not _is_retryable(error_text):
                if run_logger:
                    run_logger.log_event("ollama_call_failed_non_retryable", {
                        "context": context, "error": error_text,
                    })
                raise OllamaCallError(f"Non-retryable error in {context}: {error_text}") from e

            if attempt < RETRY_MAX_ATTEMPTS:
                delay = RETRY_BASE_DELAY_SEC * (2 ** (attempt - 1))
                if run_logger:
                    run_logger.log_retry(context, attempt, RETRY_MAX_ATTEMPTS, error_text, delay)
                print(f"      ⚠️  {context} failed (attempt {attempt}/{RETRY_MAX_ATTEMPTS}): {error_text}")
                print(f"         Retrying in {delay}s...")
                time.sleep(delay)
            else:
                if run_logger:
                    run_logger.log_event("ollama_call_failed_exhausted_retries", {
                        "context": context, "error": error_text, "attempts": RETRY_MAX_ATTEMPTS,
                    })

    raise OllamaCallError(
        f"{context} failed after {RETRY_MAX_ATTEMPTS} attempts. Last error: {last_error}"
    ) from last_error


def call_vision(prompt: str, image_path: str, model: str, run_logger=None, context: str = "vision_call") -> str:
    """Call a vision model with an image, with retry on transient failures."""
    def do_call():
        response = ollama.chat(
            model=model,
            messages=[{"role": "user", "content": prompt, "images": [image_path]}],
            options={"num_ctx": OLLAMA_NUM_CTX}
        )
        return response["message"]["content"]

    return _call_with_retry(do_call, run_logger, context)


def call_text(prompt: str, model: str, run_logger=None, context: str = "text_call") -> str:
    """Call a text model, with retry on transient failures. Strips any
    <think>...</think> reasoning block before returning."""
    def do_call():
        response = ollama.chat(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            options={"num_ctx": OLLAMA_NUM_CTX, "num_predict": OLLAMA_NUM_PREDICT}
        )
        return response["message"]["content"]

    raw = _call_with_retry(do_call, run_logger, context)
    return re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()


def call_text_with_thinking(prompt: str, model: str, run_logger=None, context: str = "text_call") -> tuple:
    """Like call_text, but also returns the <think> block separately."""
    def do_call():
        response = ollama.chat(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            options={"num_ctx": OLLAMA_NUM_CTX, "num_predict": OLLAMA_NUM_PREDICT}
        )
        return response["message"]["content"]

    raw = _call_with_retry(do_call, run_logger, context)
    think_match = re.search(r"<think>(.*?)</think>", raw, re.DOTALL)
    thinking = think_match.group(1).strip() if think_match else ""
    answer = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    return answer, thinking
