"""Starts the Tenant API over HTTPS (the api container runs this)."""
import logging
import os
import sys
import threading
import time

import uvicorn

from . import apicerts, config

PORT = 8443
CERT_DIR = os.environ.get("API_CERT_DIR", "/certs/api")


def _watch_certificate(certfile):
    """Twice a day: if the certificate is due for renewal, exit; Docker restarts the API and it renews."""
    log = logging.getLogger("api")
    while True:
        time.sleep(12 * 3600)
        try:
            if apicerts.renewal_due(certfile, CERT_DIR):
                log.warning("certificate renewal due; restarting the Tenant API to renew it")
                os._exit(0)
            if apicerts.expires_in_days(certfile) < 30:
                log.warning("the provided Tenant API certificate expires in %d days; replace it",
                            apicerts.expires_in_days(certfile))
        except Exception:
            log.exception("certificate check failed")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("api")
    if not config.TENANT_API_ENABLED:
        log.error("TENANT_API_ENABLED is not true in .env; the Tenant API stays off.")
        time.sleep(60)  # avoid a fast restart loop
        sys.exit(1)
    certfile, keyfile = apicerts.ensure(CERT_DIR, config.TENANT_API_HOSTNAME)
    log.info("Tenant API certificate expires in %d days", apicerts.expires_in_days(certfile))
    threading.Thread(target=_watch_certificate, args=(certfile,), daemon=True).start()
    log.info("Tenant API listening on https://%s:%d", config.TENANT_API_HOSTNAME, PORT)
    uvicorn.run("app.api:app", host="0.0.0.0", port=PORT, ssl_certfile=str(certfile), ssl_keyfile=str(keyfile),
                server_header=False, date_header=True, proxy_headers=False, access_log=False,
                log_config=None, workers=1, timeout_keep_alive=5, limit_concurrency=50)


if __name__ == "__main__":
    main()
