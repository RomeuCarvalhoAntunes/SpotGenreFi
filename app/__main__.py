"""Inicia a aplicação pessoal com as configurações do .env."""

import argparse
import os
from urllib.parse import urlparse

import uvicorn

from app.config import Settings
from app.setup import valid_callback


def local_port(settings):
    if not valid_callback(settings.redirect_uri):
        raise ValueError(
            "Confira SPOTIFY_REDIRECT_URI no .env: informe uma callback HTTP local válida."
        )
    callback_port = urlparse(settings.redirect_uri).port or 80
    try:
        port = int(os.getenv("SPOTGENREFI_PORT") or callback_port)
    except ValueError:
        raise ValueError("SPOTGENREFI_PORT precisa ser uma porta numérica.") from None
    if not 1 <= port <= 65535 or port != callback_port:
        raise ValueError(
            "SPOTGENREFI_PORT precisa corresponder à porta de SPOTIFY_REDIRECT_URI."
        )
    return port


def main():
    parser = argparse.ArgumentParser(description="Servidor local SpotGenreFi")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--background", action="store_true", help="Iniciar em segundo plano"
    )
    mode.add_argument(
        "--stop", action="store_true", help="Encerrar o servidor em segundo plano"
    )
    arguments = parser.parse_args()
    if arguments.stop:
        from app.launcher import LocalServer

        try:
            LocalServer().stop()
        except ValueError as error:
            raise SystemExit(str(error)) from None
        return
    settings = Settings.from_env()
    try:
        port = local_port(settings)
        if arguments.background:
            from app.launcher import LocalServer

            LocalServer().start(settings, port)
            return
    except ValueError as error:
        raise SystemExit(str(error)) from None
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=port,
        workers=1,
        access_log=False,
    )


if __name__ == "__main__":
    main()
