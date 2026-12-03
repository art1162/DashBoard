import os
import sys
from urllib.request import Request, urlopen


SERVICES = {"portal": (8061, "/telegram-site"), "dashboard": (8051, "/telegram")}


def main(command):
    service = command.removeprefix("check-")
    port, path = SERVICES[service]
    if command.startswith("check-"):
        host = os.environ.get("SCHOOL_DOMAIN", "localhost")
        probe = Request(f"http://127.0.0.1:{port}{path}", headers={"Host": host})
        with urlopen(probe, timeout=3) as response:
            response.read(64)
        return

    from miniapp import signing_key
    from waitress import serve

    key = signing_key(os.environ.pop("TELEGRAM_BOT_TOKEN"))
    if service == "portal":
        from portal_server import MAX_PHOTO, create_portal

        chat_ids = {int(value) for value in os.environ["BOT_ALLOWED_CHAT_IDS"].split(",")}
        server = create_portal(telegram_host=os.environ["SCHOOL_DOMAIN"], telegram_key=key,
                               telegram_users=chat_ids)
        max_request_size = MAX_PHOTO + 64 * 1024
    else:
        os.environ["TELEGRAM_WEBAPP_HMAC_KEY"] = key.hex()
        os.environ["TELEGRAM_MINI_APP_ONLY"] = "1"
        from app import app

        server = app.server
        max_request_size = 8 * 1024 * 1024

    # Only the HTTPS proxy exposes the container ports externally.
    serve(server, host="0.0.0.0", port=port, url_scheme="https", max_request_body_size=max_request_size)


if __name__ == "__main__":
    main(sys.argv[1])
