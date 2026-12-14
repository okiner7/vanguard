"""Точка входа Vanguard в контейнере Docker."""

import configparser
import logging
import os
from pathlib import Path

VERSION = "0.1"
MAIN_CONFIG = "configs/_main.cfg"
RESPONSE_CONFIG = "configs/auto_response.cfg"
DELIVERY_CONFIG = "configs/auto_delivery.cfg"
logger = logging.getLogger("main")


def prepare_workspace() -> None:
    for folder in ("configs", "logs", "storage/cache", "storage/plugins", "storage/products", "plugins"):
        Path(folder).mkdir(parents=True, exist_ok=True)
    for config in (RESPONSE_CONFIG, DELIVERY_CONFIG):
        with open(config, "a", encoding="utf-8"):
            pass


def main() -> int:
    if os.environ.get("VANGUARD_DOCKER") != "1" or not Path("/.dockerenv").is_file():
        logger.error(
            "Vanguard запускается через Docker. Для первой настройки выполни "
            "docker compose run --rm --build vanguard, затем docker compose up -d."
        )
        return 1

    from first_setup import first_setup
    from locales.localizer import Localizer
    from Utils import config_loader
    from Utils.exceptions import ConfigParseError
    from Utils.logger import configure_logging
    from vanguard import Vanguard

    os.chdir(Path(__file__).resolve().parent)
    try:
        prepare_workspace()
        configure_logging()
    except OSError as error:
        logger.error("Не удалось подготовить рабочие папки Vanguard. %s", error)
        return 1
    logger.info("Vanguard v%s · https://github.com/okiner7/vanguard", VERSION)

    if not Path(MAIN_CONFIG).is_file():
        try:
            first_setup()
        except (EOFError, KeyboardInterrupt):
            logger.error("Настройка прервана. Запусти docker compose run --rm vanguard в терминале.")
            return 1
        except OSError as error:
            logger.error("Не удалось сохранить конфигурацию. %s", error)
            return 1
        return 0

    try:
        main_config = config_loader.load_main_config(MAIN_CONFIG, persist_migrations=True)
        Localizer(main_config["Other"]["language"])
        response_config = config_loader.load_auto_response_config(RESPONSE_CONFIG)
        raw_response_config = config_loader.load_raw_auto_response_config(RESPONSE_CONFIG)
        delivery_config = config_loader.load_auto_delivery_config(DELIVERY_CONFIG)
    except ConfigParseError as error:
        logger.error("%s", error)
        return 1
    except (UnicodeDecodeError, configparser.Error, OSError):
        logger.error("Не удалось прочитать конфигурацию. Проверь синтаксис файлов и кодировку UTF-8.")
        return 1

    try:
        Vanguard(main_config, delivery_config, response_config, raw_response_config, VERSION).init().run()
    except KeyboardInterrupt:
        logger.info("Vanguard остановлен.")
    except Exception:
        logger.exception("Vanguard завершился с ошибкой.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
