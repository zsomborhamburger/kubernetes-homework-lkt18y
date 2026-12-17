import concurrent.futures
import logging
import math
import os
import signal
import socket
import sys
import time
from flask import Flask, jsonify, request
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

APP_VERSION = "2.0"
MAX_COMPUTE_SECONDS = 15.0

app = Flask(__name__)


def is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    limit = math.isqrt(n)
    for i in range(3, limit + 1, 2):
        if n % i == 0:
            return False
    return True


def compute_primes_for_duration(duration: float) -> tuple[int, float]:
    start = time.monotonic()
    deadline = start + duration
    candidate = 2
    primes_found = 0

    while time.monotonic() < deadline:
        if is_prime(candidate):
            primes_found += 1
        candidate += 1

    elapsed = round(time.monotonic() - start, 2)
    return primes_found, elapsed


@app.route("/api/message", methods=["GET"])
def api_message():
    return jsonify(
        {
            "message": "Hello from Python v2.0!",
            "application": "Kubernetes homework",
        }
    )


@app.route("/api/info", methods=["GET"])
def api_info():
    return jsonify(
        {
            "hostname": socket.gethostname(),
            "version": APP_VERSION,
        }
    )


@app.route("/api/compute", methods=["GET"])
def api_compute():
    raw_seconds = request.args.get("seconds", "5")
    try:
        seconds = float(raw_seconds)
    except ValueError:
        return jsonify({"error": "Invalid 'seconds' query parameter"}), 400

    if seconds <= 0:
        seconds = 1.0
    if seconds > MAX_COMPUTE_SECONDS:
        seconds = MAX_COMPUTE_SECONDS

    primes_found, elapsed = compute_primes_for_duration(seconds)
    return jsonify(
        {
            "hostname": socket.gethostname(),
            "execution_time": elapsed,
            "calculation": "prime numbers",
            "result": primes_found,
        }
    )


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "healthy"}), 200


def run_server() -> None:
    logger.info(
        "Starting Python backend server (version=%s, hostname=%s) on port 5000",
        APP_VERSION,
        socket.gethostname(),
    )
    app.run(host="0.0.0.0", port=5000, threaded=True)


def run_load_generator() -> None:
    required_vars = [
        "BACKEND_URL",
        "REQUEST_INTERVAL",
        "COMPUTE_DURATION",
        "CONCURRENT_REQUESTS",
    ]
    missing = [var for var in required_vars if not os.environ.get(var)]
    if missing:
        logger.error("Missing required environment variables: %s", ", ".join(missing))
        sys.exit(1)

    backend_url = os.environ["BACKEND_URL"].rstrip("/")
    request_interval = float(os.environ["REQUEST_INTERVAL"])
    compute_duration = float(os.environ["COMPUTE_DURATION"])
    concurrent_requests = int(os.environ["CONCURRENT_REQUESTS"])

    target_url = f"{backend_url}/api/compute"
    stop_requested = False

    def handle_signal(signum, _frame):
        nonlocal stop_requested
        logger.info("Received signal %s, shutting down load generator...", signum)
        stop_requested = True

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    logger.info(
        "Starting load generator: target=%s, interval=%ss, compute_duration=%ss, concurrent_requests=%d",
        target_url,
        request_interval,
        compute_duration,
        concurrent_requests,
    )

    def send_single_request(req_id: int) -> None:
        try:
            resp = requests.get(
                target_url,
                params={"seconds": compute_duration},
                timeout=max(30.0, compute_duration + 15.0),
            )
            if resp.status_code == 200:
                data = resp.json()
                logger.info(
                    "Request #%d OK (200) -> pod=%s, execution_time=%ss, primes=%s",
                    req_id,
                    data.get("hostname"),
                    data.get("execution_time"),
                    data.get("result"),
                )
            else:
                logger.warning(
                    "Request #%d returned HTTP %d: %s",
                    req_id,
                    resp.status_code,
                    resp.text[:200],
                )
        except requests.RequestException as exc:
            logger.error("Request #%d connection error: %s", req_id, exc)

    batch_num = 0
    while not stop_requested:
        batch_num += 1
        logger.info(
            "--- Starting batch #%d (%d concurrent requests) ---",
            batch_num,
            concurrent_requests,
        )
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=concurrent_requests
        ) as executor:
            futures = [
                executor.submit(send_single_request, i + 1)
                for i in range(concurrent_requests)
            ]
            concurrent.futures.wait(futures)

        if stop_requested:
            break

        logger.info("Batch #%d finished. Sleeping %ss...", batch_num, request_interval)
        sleep_end = time.monotonic() + request_interval
        while not stop_requested and time.monotonic() < sleep_end:
            time.sleep(min(0.5, max(0.0, sleep_end - time.monotonic())))


def main() -> None:
    mode = os.environ.get("APP_MODE", "server").strip().lower()
    if mode == "server":
        run_server()
    elif mode == "load-generator":
        run_load_generator()
    else:
        logger.error(
            "Unsupported APP_MODE='%s'. Expected 'server' or 'load-generator'.", mode
        )
        sys.exit(1)


if __name__ == "__main__":
    main()