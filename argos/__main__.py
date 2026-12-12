import logging
import webbrowser

from argos.config import Config
from argos.server import create_server


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = Config.from_environment()
    server = create_server(config)
    address = f"http://127.0.0.1:{config.port}"
    print(f"ARGOS est prêt : {address}")
    print("Arrête le serveur avec Ctrl+C.")
    try:
        webbrowser.open(address)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt d'ARGOS.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
