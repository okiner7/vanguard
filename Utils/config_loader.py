"""
В данном модуле написаны функции для валидации конфигов.
"""
import configparser
from configparser import ConfigParser, SectionProxy
import os
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile

from Utils.exceptions import (ParamNotFoundError, EmptyValueError, ValueNotValidError, SectionNotFoundError,
                              ConfigParseError, ProductsFileNotFoundError, NoProductVarError,
                              SubCommandAlreadyExists, DuplicateSectionErrorWrapper)
from Utils.vanguard_tools import hash_password, build_proxy


def check_param(param_name: str, section: SectionProxy, valid_values: list[str | None] | None = None,
                raise_if_not_exists: bool = True) -> str | None:
    """
    Проверяет, существует ли в переданной секции указанный параметр и если да, валидно ли его значение.

    :param param_name: название параметра.
    :param section: объект секции.
    :param valid_values: валидные значения. Если None, любая строка - валидное значение.
    :param raise_if_not_exists: возбуждать ли исключение, если параметр не найден.

    :return: Значение ключа, если ключ найден и его значение валидно. Если ключ не найден и
    raise_ex_if_not_exists == False - возвращает None. В любом другом случае возбуждает исключения.
    """
    if param_name not in section:
        if raise_if_not_exists:
            raise ParamNotFoundError(param_name)
        return None

    value = section[param_name].strip()

    # Если значение пустое ("", оно не может быть None)
    if not value:
        if valid_values and None in valid_values:
            return value
        raise EmptyValueError(param_name)

    if valid_values and valid_values != [None] and value not in valid_values:
        raise ValueNotValidError(param_name, value, valid_values)
    return value


def create_config_obj(config_path: str | Path) -> ConfigParser:
    """
    Создает объект конфига с нужными настройками.

    :param config_path: путь до файла конфига.

    :return: объект конфига.
    """
    config = ConfigParser(delimiters=(":",), interpolation=None)
    config.optionxform = str
    with open(config_path, encoding="utf-8") as file:
        config.read_file(file)
    return config


def save_config(config: ConfigParser, file_path: str | Path) -> None:
    """Записывает конфиг целиком, сохраняя прежний файл при ошибке."""
    path = Path(file_path).resolve()
    try:
        original = path.stat()
    except FileNotFoundError:
        original = None
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            config.write(file)
            file.flush()
            if original is not None:
                if os.geteuid() == 0:
                    os.fchown(file.fileno(), original.st_uid, original.st_gid)
                os.fchmod(file.fileno(), S_IMODE(original.st_mode))
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


_MAIN_DEFAULTS = {
    "FunPay": {"oldMsgGetMode": "0", "keepSentMessagesUnread": "0", "locale": "ru"},
    "Greetings": {"ignoreSystemMessages": "0", "greetingsCooldown": "2", "onlyNewChats": "0"},
    "Telegram": {"blockLogin": "0", "proxy": ""},
    "OrderConfirm": {"watermark": "1"},
    "NewMessageView": {"showImageName": "1"},
    "Other": {"language": "ru"},
}


def migrate_main_config(config: ConfigParser) -> bool:
    """Применяет совместимые изменения к уже прочитанному конфигу."""
    changed = False
    for section_name, defaults in _MAIN_DEFAULTS.items():
        section = config[section_name]
        for name, value in defaults.items():
            if name not in section:
                section[name] = value
                changed = True

    if config.remove_option("Greetings", "cacheInitChats"):
        changed = True

    other = config["Other"]
    if other["language"] == "eng":
        other["language"] = "en"
        changed = True
    if "𝑪𝒂𝒓𝒅𝒊𝒏𝒂𝒍" in other.get("watermark", ""):
        other["watermark"] = "🐦"
        changed = True

    telegram = config["Telegram"]
    if "secretKeyHash" not in telegram and telegram.get("secretKey"):
        telegram["secretKeyHash"] = hash_password(telegram.pop("secretKey"))
        changed = True

    proxy = config["Proxy"]
    if "proxy" not in proxy:
        host = proxy.get("ip", "")
        port = proxy.get("port", "")
        proxy["proxy"] = build_proxy(None, proxy.get("login", ""), proxy.get("password", ""), host, port) if (
            host and port
        ) else ""
        for name in ("login", "password", "ip", "port"):
            config.remove_option("Proxy", name)
        changed = True
    return changed


def load_main_config(config_path: str | Path, *, persist_migrations: bool = False) -> ConfigParser:
    """Проверяет основной конфиг и при необходимости сохраняет проверенную миграцию."""
    config_path = os.fspath(config_path)
    config = create_config_obj(config_path)
    values = {
        "FunPay": {
            "golden_key": "any",
            "user_agent": "any+empty",
            "autoRaise": ["0", "1"],
            "autoResponse": ["0", "1"],
            "autoDelivery": ["0", "1"],
            "multiDelivery": ["0", "1"],
            "autoRestore": ["0", "1"],
            "autoDisable": ["0", "1"],
            "oldMsgGetMode": ["0", "1"],
            "keepSentMessagesUnread": ["0", "1"],
            "locale": ["ru", "en", "uk"]
        },

        "Telegram": {
            "enabled": ["0", "1"],
            "token": "any+empty",
            "secretKeyHash": "any",
            "proxy": "any+empty",
            "blockLogin": ["0", "1"]
        },

        "BlockList": {
            "blockDelivery": ["0", "1"],
            "blockResponse": ["0", "1"],
            "blockNewMessageNotification": ["0", "1"],
            "blockNewOrderNotification": ["0", "1"],
            "blockCommandNotification": ["0", "1"]
        },

        "NewMessageView": {
            "includeMyMessages": ["0", "1"],
            "includeFPMessages": ["0", "1"],
            "includeBotMessages": ["0", "1"],
            "notifyOnlyMyMessages": ["0", "1"],
            "notifyOnlyFPMessages": ["0", "1"],
            "notifyOnlyBotMessages": ["0", "1"],
            "showImageName": ["0", "1"]
        },

        "Greetings": {
            "ignoreSystemMessages": ["0", "1"],
            "onlyNewChats": ["0", "1"],
            "sendGreetings": ["0", "1"],
            "greetingsText": "any",
            "greetingsCooldown": "any"
        },

        "OrderConfirm": {
            "watermark": ["0", "1"],
            "sendReply": ["0", "1"],
            "replyText": "any"
        },

        "ReviewReply": {
            "star1Reply": ["0", "1"],
            "star2Reply": ["0", "1"],
            "star3Reply": ["0", "1"],
            "star4Reply": ["0", "1"],
            "star5Reply": ["0", "1"],
            "star1ReplyText": "any+empty",
            "star2ReplyText": "any+empty",
            "star3ReplyText": "any+empty",
            "star4ReplyText": "any+empty",
            "star5ReplyText": "any+empty",
        },

        "Proxy": {
            "enable": ["0", "1"],
            "proxy": "any+empty",
            "check": ["0", "1"]
        },

        "Other": {
            "watermark": "any+empty",
            "requestsDelay": [str(i) for i in range(1, 101)],
            "language": ["ru", "en", "uk"]
        }
    }

    for section_name in values:
        if section_name not in config:
            raise ConfigParseError(config_path, section_name, SectionNotFoundError())

    changed = migrate_main_config(config)
    for section_name, rules in values.items():
        for param_name, allowed in rules.items():
            if allowed == "any":
                allowed = None
            elif allowed == "any+empty":
                allowed = [None]
            try:
                check_param(param_name, config[section_name], valid_values=allowed)
            except (ParamNotFoundError, EmptyValueError, ValueNotValidError) as error:
                raise ConfigParseError(config_path, section_name, error) from error

    if changed and persist_migrations:
        save_config(config, config_path)
    return config


def load_auto_response_config(config_path: str):
    """
    Парсит и проверяет на правильность конфиг команд.

    :param config_path: путь до конфига команд.

    :return: спарсеный конфиг команд.
    """
    try:
        config = create_config_obj(config_path)
    except configparser.DuplicateSectionError as e:
        raise ConfigParseError(config_path, e.section, DuplicateSectionErrorWrapper())

    command_sets = []
    for command in config.sections():
        try:
            check_param("response", config[command])
            check_param("telegramNotification", config[command], valid_values=["0", "1"], raise_if_not_exists=False)
            check_param("enabled", config[command], valid_values=["0", "1"], raise_if_not_exists=False)
            check_param("notificationText", config[command], raise_if_not_exists=False)
        except (ParamNotFoundError, EmptyValueError, ValueNotValidError) as e:
            raise ConfigParseError(config_path, command, e)

        if not config.has_option(command, "enabled"):
            config.set(command, "enabled", "1")

        if "|" in command:
            command_sets.append(command)

    for command_set in command_sets:
        commands = command_set.split("|")
        parameters = config[command_set]

        for new_command in commands:
            new_command = new_command.strip()
            if not new_command:
                continue
            if new_command in config.sections():
                raise ConfigParseError(config_path, command_set, SubCommandAlreadyExists(new_command))
            config.add_section(new_command)
            for param_name in parameters:
                config.set(new_command, param_name, parameters[param_name])
    return config


def load_raw_auto_response_config(config_path: str):
    """
    Загружает исходный конфиг автоответчика.

    :param config_path: путь до конфига команд.

    :return: спарсеный конфиг команд.
    """
    config = create_config_obj(config_path)
    for raw_commands in config.sections():
        if not config.has_option(raw_commands, "enabled"):
            config.set(raw_commands, "enabled", "1")
    return config


def load_auto_delivery_config(config_path: str):
    """
    Парсит и проверяет на правильность конфиг автовыдачи.

    :param config_path: путь до конфига автовыдачи.

    :return: спарсеный конфиг товаров для автовыдачи.
    """
    try:
        config = create_config_obj(config_path)
    except configparser.DuplicateSectionError as e:
        raise ConfigParseError(config_path, e.section, DuplicateSectionErrorWrapper())

    for lot_title in config.sections():
        try:
            lot_response = check_param("response", config[lot_title])
            products_file_name = check_param("productsFileName", config[lot_title], raise_if_not_exists=False)
            check_param("disable", config[lot_title], valid_values=["0", "1"], raise_if_not_exists=False)
            check_param("disableAutoRestore", config[lot_title], valid_values=["0", "1"], raise_if_not_exists=False)
            check_param("disableAutoDisable", config[lot_title], valid_values=["0", "1"], raise_if_not_exists=False)
            check_param("disableAutoDelivery", config[lot_title], valid_values=["0", "1"], raise_if_not_exists=False)
            if products_file_name is None:
                # Если данного параметра нет, то в текущем лоте более нечего проверять -> переход на след. итерацию.
                continue
        except (ParamNotFoundError, EmptyValueError, ValueNotValidError) as e:
            raise ConfigParseError(config_path, lot_title, e)

        # Проверяем, существует ли файл.
        if not os.path.exists(f"storage/products/{products_file_name}"):
            raise ConfigParseError(config_path, lot_title,
                                   ProductsFileNotFoundError(f"storage/products/{products_file_name}"))

        # Проверяем, есть ли хотя бы 1 переменная $product в тексте response.
        if "$product" not in lot_response:
            raise ConfigParseError(config_path, lot_title, NoProductVarError())
    return config
