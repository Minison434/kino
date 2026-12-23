# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Interface language: English by default, Russian under a Russian locale. Also YouTube hl/gl from the locale."""
import os
import re

_LOCALE_RE = re.compile(r"^([a-z]{2,3})(?:_([A-Z]{2}))?(?:[.@].*)?$")

RU = {
    # player
    "Sound card not found, playing without sound": "Звуковая карта не найдена, играю без звука",
    "No sound: this video has no audio track": "Звука нет: в этом видео нет звуковой дорожки",
    "No audio device, playing without sound": "Нет звукового устройства, играю без звука",
    "yt-dlp could not open the link: {last}": "yt-dlp не открыл ссылку: {last}",
    "Recovering sound…": "Восстанавливаю звук…",
    "Sound did not open, playing without sound": "Звук не открылся, играю без звука",
    "Volume: {n}%": "Громкость: {n}%",
    "Brightness: {n}%": "Яркость: {n}%",
    "Brightness: no access": "Яркость: нет доступа",
    # command line and notifications
    "Could not switch the screen (VT)": "Не удалось переключить экран (VT)",
    "Video did not start: start timeout": "Видео не запустилось: таймаут старта",
    "The player hung and was stopped": "Плеер завис и остановлен",
    "The player exited with an error": "Плеер завершился с ошибкой",
    "Video froze, the position is saved": "Видео зависло, место сохранено",
    "The old player is still alive, wait or reboot the device":
        "Старый плеер ещё жив, подождите или перезагрузите устройство",
    "Watch a video with mpv": "Смотреть видео через mpv",
    "Referer for the request": "Referer для запроса",
    "User-Agent for the request": "User-Agent для запроса",
    "cookies file (Netscape)": "файл cookies (Netscape)",
    "delete the cookies file on exit": "удалить файл cookies при выходе",
    "title": "заголовок",
    "start at this second": "начать с секунды",
    "maximum video height (does not apply to a direct media link)": "максимальная высота видео (на прямую ссылку на медиа не действует)",
    "position key instead of the url (for links with expiring tokens)":
        "ключ позиции просмотра вместо url (для ссылок с истекающими токенами)",
    "separate audio track (http/https) for a direct media link":
        "отдельная дорожка звука (http/https) для прямой ссылки на медиа",
    "http(s) link or local file": "http(s)-ссылка или локальный файл",
    "Opening video…": "Открываю видео…",
    "kino: need an http(s) link or an existing local file": "kino: нужна http(s)-ссылка или существующий локальный файл",
    "kino: --audio-url needs an http(s) link": "kino: --audio-url нужна http(s)-ссылка",
    "kino: --start cannot be negative": "kino: --start не может быть отрицательным",
    "Config error: {e}": "Ошибка конфига: {e}",
    "Something is already playing": "Уже идёт воспроизведение",
    # config
    "[player] env: expected K=V, got {tok}": "[player] env: ожидалось K=V, получено {tok}",
    "[{section}] {key}: an integer is required": "[{section}] {key}: нужно целое число",
    "[{section}] {key}: yes or no is required": "[{section}] {key}: нужно yes/no",
    "[player] cmd is empty": "[player] cmd пустая",
    "[resolve] yt_dlp is empty": "[resolve] yt_dlp пустая",
    "[youtube] player_client: letters, digits, _ - and commas only":
        "[youtube] player_client: только латинские буквы, цифры, _ - и запятые",
    # resolving
    "yt-dlp returned unreadable JSON": "yt-dlp вернул непонятный JSON",
    "yt-dlp: no video track": "yt-dlp: нет видеодорожки",
    "yt-dlp: no video link": "yt-dlp: нет ссылки на видео",
    "The site is protected (DRM), it will not play": "Сайт защищён (DRM), здесь не сыграет",
    "code {rc}": "код {rc}",
    "yt-dlp not found": "yt-dlp не найден",
    "yt-dlp did not start: {e}": "yt-dlp не запустился: {e}",
    "yt-dlp: resolving timed out": "yt-dlp: таймаут разбора ссылки",
    "YouTube refused, open it in the browser or try later": "YouTube отказал, откройте в браузере или попробуйте позже",
    # waiting window
    "{n} s": "{n} с",
    "Cancel": "Отмена",
    # native host
    "{key}: a string is expected": "{key}: ожидается строка",
    "{key}: control characters are not allowed": "{key}: управляющие символы недопустимы",
    "bad address: an http(s) link is required": "недопустимый адрес: нужна http(s)-ссылка",
    "bad audio address: an http(s) link is required": "недопустимый адрес аудио: нужна http(s)-ссылка",
    "cookies: a list is expected": "cookies: ожидается список",
    "could not start kino: {e}": "не удалось запустить kino: {e}",
    "the request must be a JSON object": "запрос должен быть JSON-объектом",
    "unknown command: {cmd}": "неизвестная команда: {cmd}",
    "request is larger than 1 MB": "запрос больше 1 МБ",
    "bad JSON": "некорректный JSON",
    "internal host error": "внутренняя ошибка хоста",
    # YouTube app
    "No reply from YouTube: {e}": "Нет ответа от YouTube: {e}",
    "Channel feed not parsed: {e}": "Лента канала не разобрана: {e}",
    "Empty query": "Пустой запрос",
    "Need an @handle, a channel link or an id like UC...": "Нужен @ник, ссылка на канал или id вида UC...",
    "Channel {name} not found": "Канал {name} не найден",
    "Bad channel id": "Некорректный id канала",
    "Quality: 480 or 720": "Качество: 480 или 720",
    "{n} views": "{n} просмотров",
    "Light YouTube": "YouTube лёгкий",
    "Error: {e}": "Ошибка: {e}",
    "Search": "Поиск",
    "Subscriptions": "Подписки",
    "History": "История",
    "Link": "Ссылка",
    "Close": "Закрыть",
    "History is empty": "История пуста",
    "(untitled)": "(без названия)",
    "Opening…": "Открываю…",
    "Did not start: {e}": "Не запустилось: {e}",
    "What to find on YouTube": "Что найти на YouTube",
    "Find": "Найти",
    "Type a query": "Введите запрос",
    "Searching…": "Ищу…",
    "Nothing found": "Ничего не найдено",
    "@handle, link or UC id of a channel": "@handle, ссылка или UC-id канала",
    "Add channel": "Добавить канал",
    "Update": "Обновить",
    "No channels": "Каналов нет",
    "Remove": "Удалить",
    "Type an @handle, a link or a channel id": "Введите @handle, ссылку или id канала",
    "Adding the channel…": "Добавляю канал…",
    "Channel added: {name}": "Добавлен канал: {name}",
    "No channels. Add a channel above.": "Нет каналов. Добавьте канал выше.",
    "Loading the feed…": "Загружаю ленту…",
    "No new videos": "Новых видео нет",
    "Channels not loaded: {n}": "Не загрузилось каналов: {n}",
    "Watch history": "История просмотров",
    "Clear": "Очистить",
    "Not cleared: {e}": "Не очищено: {e}",
    "Link http(s)://…": "Ссылка http(s)://…",
    "Paste": "Вставить",
    "Watch": "Смотреть",
    "A link starting with http:// or https:// is required": "Нужна ссылка, начинающаяся с http:// или https://",
    "Light YouTube app": "Лёгкое приложение YouTube",
    "open the Link tab at once": "открыть сразу вкладку «Ссылка»",
    "kino-youtube: no display": "kino-youtube: нет дисплея",
}


def _locale_value():
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name)
        if value:
            return value
    return ""


def language():
    return "ru" if _locale_value().startswith("ru") else "en"


def tr(text):
    """text in the interface language; text itself is the English version and the dictionary key."""
    return RU.get(text, text) if language() == "ru" else text


def views_text(count):
    number = f"{count:,}"
    if language() == "ru":
        number = number.replace(",", " ")
    return tr("{n} views").format(n=number)


def youtube_locale():
    """(hl, gl) from the locale; C, POSIX, unknown or without a region: the en / US fallback."""
    m = _LOCALE_RE.match(_locale_value())
    if not m:
        return "en", "US"
    return m.group(1), m.group(2) or "US"
