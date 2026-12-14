"""
В данном модуле написана подпрограмма первичной настройки Vanguard.
"""

from configparser import ConfigParser
from getpass import getpass

import telebot

from Utils.config_loader import save_config
from Utils.vanguard_tools import build_proxy, check_proxy, hash_password, validate_proxy

default_config = {
    "FunPay": {
        "golden_key": "",
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/109.0.0.0 Safari/537.36",
        "autoRaise": "0",
        "autoResponse": "0",
        "autoDelivery": "0",
        "multiDelivery": "0",
        "autoRestore": "0",
        "autoDisable": "0",
        "oldMsgGetMode": "0",
        "locale": "ru"
    },
    "Telegram": {
        "enabled": "0",
        "token": "",
        "secretKeyHash": "ХешСекретногоПароля",
        "blockLogin": "0",
        "proxy": ""
    },

    "BlockList": {
        "blockDelivery": "0",
        "blockResponse": "0",
        "blockNewMessageNotification": "0",
        "blockNewOrderNotification": "0",
        "blockCommandNotification": "0"
    },

    "NewMessageView": {
        "includeMyMessages": "1",
        "includeFPMessages": "1",
        "includeBotMessages": "0",
        "notifyOnlyMyMessages": "0",
        "notifyOnlyFPMessages": "0",
        "notifyOnlyBotMessages": "0",
        "showImageName": "1"
    },

    "Greetings": {
        "ignoreSystemMessages": "0",
        "onlyNewChats": "0",
        "sendGreetings": "0",
        "greetingsText": "Привет, $chat_name!",
        "greetingsCooldown": "2"
    },

    "OrderConfirm": {
        "watermark": "1",
        "sendReply": "0",
        "replyText": "$username, спасибо за подтверждение заказа $order_id!\nЕсли не сложно, оставь, пожалуйста, отзыв!"
    },

    "ReviewReply": {
        "star1Reply": "0",
        "star2Reply": "0",
        "star3Reply": "0",
        "star4Reply": "0",
        "star5Reply": "0",
        "star1ReplyText": "",
        "star2ReplyText": "",
        "star3ReplyText": "",
        "star4ReplyText": "",
        "star5ReplyText": "",
    },

    "Proxy": {
        "enable": "0",
        "proxy": "",
        "check": "0"
    },

    "Other": {
        "watermark": "🐦",
        "requestsDelay": "4",
        "language": "ru"
    }
}


def create_config_obj(settings: dict) -> ConfigParser:
    config = ConfigParser(delimiters=(":",), interpolation=None)
    config.optionxform = str
    config.read_dict(settings)
    return config


def input_proxy(service: str) -> str:
    prompt = f"Прокси для {service} в формате scheme://login:password@ip:port или ip:port (Enter — пропустить): "
    while address := getpass(prompt).strip():
        try:
            proxy = build_proxy(*validate_proxy(address))
            if check_proxy({"http": proxy, "https": proxy}):
                return proxy
        except ValueError:
            pass
        print("Прокси не прошёл проверку. Проверь адрес и реквизиты.")
    return ""


def input_telegram_token() -> str:
    while True:
        token = getpass("API-токен Telegram-бота от @BotFather: ").strip()
        bot_id, separator, secret = token.partition(":")
        if not (bot_id.isascii() and bot_id.isdecimal() and separator and secret):
            print("Неправильный формат токена Telegram.")
            continue
        try:
            telebot.TeleBot(token).get_me()
        except telebot.apihelper.ApiTelegramException as error:
            print(f"Telegram отклонил запрос (код {error.error_code}). Проверь токен.")
        except (telebot.apihelper.ApiException, OSError):
            print("Не удалось подключиться к Telegram. Проверь сеть или прокси.")
        else:
            return token


def input_password() -> str:
    while True:
        password = getpass("Пароль для панели бота: ").strip()
        if (
            len(password) >= 8 and len(password.encode("utf-8")) <= 72
            and any(char.islower() for char in password)
            and any(char.isupper() for char in password)
            and any(char.isdigit() for char in password)
        ):
            return password
        print("Нужно от 8 символов до 72 байт, заглавная и строчная буквы и цифра.")


def first_setup() -> None:
    config = create_config_obj(default_config)
    print("Первичная настройка Vanguard.")

    while True:
        golden_key = getpass("golden_key аккаунта FunPay: ").strip()
        if len(golden_key) == 32:
            break
        print("golden_key должен содержать 32 символа.")
    config["FunPay"]["golden_key"] = golden_key

    user_agent = input("User-Agent для FunPay (Enter — по умолчанию): ").strip()
    if user_agent:
        config["FunPay"]["user_agent"] = user_agent

    telegram_proxy = input_proxy("Telegram")
    telebot.apihelper.proxy = {"http": telegram_proxy, "https": telegram_proxy} if telegram_proxy else None
    config["Telegram"].update({
        "enabled": "1",
        "token": input_telegram_token(),
        "secretKeyHash": hash_password(input_password()),
        "proxy": telegram_proxy,
    })

    funpay_proxy = input_proxy("FunPay")
    if funpay_proxy:
        config["Proxy"].update({"proxy": funpay_proxy, "enable": "1", "check": "1"})

    save_config(config, "configs/_main.cfg")
    print("Настройки сохранены. Выполни docker compose up -d и напиши своему Telegram-боту.")
