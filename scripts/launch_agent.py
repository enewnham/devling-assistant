import subprocess
import time

SERVICE_NOT_FOUND = 113
UNLOAD_TIMEOUT = 10
POLL_INTERVAL = 0.1


def launchctl(*args: str) -> None:
    subprocess.run(["/bin/launchctl", *args], check=True)


def service_status(service: str, *, timeout: float | None = None) -> int:
    result = subprocess.run(
        ["/bin/launchctl", "print", service],
        capture_output=True,
        check=False,
        timeout=timeout,
    )
    return result.returncode


def unload(service: str) -> bool:
    if service_status(service) != 0:
        return False
    launchctl("bootout", service)
    return True


def unload_for_install(service: str) -> None:
    if not unload(service):
        return

    deadline = time.monotonic() + UNLOAD_TIMEOUT
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status = service_status(service, timeout=remaining)
        except subprocess.TimeoutExpired:
            break
        if status == SERVICE_NOT_FOUND:
            return
        if status != 0:
            raise SystemExit(
                f"launchctl print {service} failed with exit status {status}"
            )
        time.sleep(min(POLL_INTERVAL, remaining))

    raise SystemExit(
        f"Timed out after {UNLOAD_TIMEOUT}s waiting for {service} to unload."
    )
