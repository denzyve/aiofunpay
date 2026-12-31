# aiofunpay

Асинхронная Python-библиотека для [официального API FunPay](https://funpay.com/api/openapi).
Подходит любому приложению: скрипту, веб-сервису, настольной программе, боту.

> **Библиотека неофициальная.** Она не связана с FunPay, не одобрена им и не поддерживается им.
> Вы используете её на свой риск.

```python
import asyncio

from aiofunpay import FunPayClient


async def main():
    async with FunPayClient("ваш golden_key", client_name="MyApp/1.0") as client:
        account = await client.get_account()
        print(account.username, account.rating)


asyncio.run(main())
```

`client_name` — название и версия **вашей** программы. FunPay просит указывать их в каждом запросе.

## Установка

Нужен Python 3.11 или новее. На PyPI библиотеки пока нет, поэтому установите её из папки проекта.
Команды для PowerShell:

```powershell
py -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[examples]"
```

### Где взять golden_key

Это cookie, по которой FunPay узнаёт вас. В браузере, где вы вошли на funpay.com, нажмите F12,
откройте Application (в Firefox — «Хранилище») → Cookies → `https://funpay.com`
и скопируйте значение `golden_key`.

**Кто знает golden_key, тот управляет вашим аккаунтом.** Не оставляйте его в коде и никому
не отправляйте. Скопируйте `.env.example` в `.env` и впишите ключ туда: этот файл исключён из git.

## Заказы

```python
order = await client.get_order("ENHZGW8Q")
print(order.status, order.amount, order.currency)
print(order.description, order.buyer.name)
```

Если заказа нет или он вам недоступен, возникнет `OrderNotFoundError`.

Несколько заказов сразу, от 1 до 100. Ненайденных в словаре не будет:

```python
orders = await client.get_orders(["ENHZGW8Q", "SFY4T8J7"])
for uid, order in orders.items():
    print(uid, order.status)
```

Заказы приходят со всеми данными. Если нужны только статусы и суммы, добавьте `full=False`:
ответ будет меньше, но без описания, данных товара, имён и отзыва.

Игры и разделы сайта возвращает `await client.get_catalog()`.
Язык названий задаёт `language="ru"`, `"en"` или `"uk"`: для всего клиента или для одного вызова.

## События

Библиотека сообщает, когда заказ оплатили, закрыли, вернули или открыли снова.
Получать события можно двумя способами, выберите удобный.

**Обработчики**, как в aiogram:

```python
from aiofunpay import EventType


@client.on_event(EventType.ORDER_PAID)
async def on_paid(event):
    order = await client.get_order(event.order.order_uid)
    print("Оплачен:", order.description)


@client.on_event()  # все события
async def on_any(event):
    print(event.type, event.order.order_uid)


await client.start_polling()
```

Обработчики выполняются по очереди. Ошибка в одном попадёт в лог и не остановит остальные.

**Цикл**:

```python
async for event in client.listen_events():
    print(event.type, event.order.order_uid)
```

Здесь ошибка в вашем коде остановит цикл, как в любом другом цикле Python.

Оба способа работают, пока вы не отмените задачу или не закроете клиент.
Чтобы программа занималась и другими делами, запустите их в фоне:
`asyncio.create_task(client.start_polling())`.

### Что важно знать о событиях

- **События, случившиеся, пока программа выключена, пропускаются.** Если они важны, см. ниже.
- **Перед действием перечитайте заказ.** Событие рассказывает о прошлом: заказ уже могли закрыть.
- **Событие может прийти дважды.** Если вы выдаёте товар автоматически, храните список выданных
  заказов. Проверки статуса мало: выданный заказ остаётся `paid`, пока его не подтвердят.
- **Есть и продажи, и покупки.** Вашу роль показывает `event.order.role`: `seller` или `buyer`.
- **Новое проверяется раз в 5 секунд.** Изменить паузу можно так: `poll_interval=10`.

### Не пропускать события во время простоя

```python
await client.start_polling(resume=True)
```

Библиотека запомнит, до какого места прочитала ленту событий, и после перезапуска продолжит
с него. То же умеет `listen_events(resume=True)`. Место сохраняется после обработки, поэтому
после сбоя несколько последних событий могут прийти снова.

Файл с этим местом лежит в папке `aiofunpay` внутри стандартной папки данных пользователя:

| Система | Папка |
|---|---|
| Windows | `%LOCALAPPDATA%` |
| Linux | `$XDG_DATA_HOME` или `~/.local/share` |
| macOS | `~/Library/Application Support` |

- Секретов в файле нет. У каждого аккаунта и каждого названия программы он свой.
  Новая версия программы продолжает с того же места.
- **В Docker** подключите эту папку как том, иначе место пропадёт вместе с контейнером.
- Не запускайте одну и ту же программу с `resume=True` дважды одновременно.
- Если программа не работала слишком долго, FunPay может уже не отдать старые события.
  Тогда в логе появится предупреждение. Списка всех заказов в официальном API нет,
  так что пропущенные проверьте на сайте.

Опытным пользователям: своё хранилище, например базу данных, можно передать в `storage`.
Нужны два метода, они описаны в `CursorStorage`. Готовый `FileCursorStorage("путь")` пишет
в выбранный файл. Отдельную страницу ленты возвращает `get_events(after)`.

## Ошибки

```python
from aiofunpay import AuthError, FunPayError

try:
    account = await client.get_account()
except AuthError:
    print("Ключ не подошёл, нужен новый golden_key")
except FunPayError as error:
    print("Не получилось:", error)
```

| Ошибка | Когда возникает |
|---|---|
| `AuthError` | ключ не принят (HTTP 401/403) или сессия завершена |
| `OrderNotFoundError` | заказ не найден или недоступен |
| `RateLimitError` | слишком много запросов (HTTP 429) |
| `ServerError` | сбой на стороне FunPay (HTTP 5xx) |
| `NetworkError` | нет связи или ответ не пришёл вовремя |
| `ApiError` | прочий неуспешный или непонятный ответ |
| `StorageError` | не удалось прочитать или записать файл `FileCursorStorage` |

Все они наследуются от `FunPayError`.

Повторять запросы самому не нужно. После неудачи библиотека ждёт 5 секунд, затем 10, 20
и так далее до 5 минут. Обычный вызов делает до трёх попыток. Чтение событий повторяется
без ограничения и останавливается только на `AuthError`.

Если FunPay долго недоступен, обычный вызов может ждать несколько минут.
Когда ответ нужен быстро, ограничьте время:

```python
async with asyncio.timeout(40):
    account = await client.get_account()
```

## В своём приложении

Создайте один клиент на аккаунт и пользуйтесь им всё время работы.
Если `async with` неудобен, например в веб-сервисе, вызовите `await client.open()` при запуске
и `await client.close()` при завершении. Закрытие само остановит чтение событий.

Примеры в папке [examples](examples) берут ключи из `.env`:

| Файл | Что показывает |
|---|---|
| [quickstart.py](examples/quickstart.py) | аккаунт и новые события |
| [background_worker.py](examples/background_worker.py) | события в фоне обычного приложения |
| [aiogram_bot.py](examples/aiogram_bot.py) | Telegram-бот сообщает о продажах |

```powershell
.\.venv\Scripts\python.exe examples\quickstart.py
```

## Полезно знать

- Суммы имеют тип `Decimal`, а не `float`, чтобы копейки не терялись при расчётах.
- У заблокированного аккаунта `currency`, `is_seller`, `balances`, `deal` и `rating` могут быть `None`.
- Если FunPay добавит новый статус, библиотека не сломается: вы получите его обычной строкой.
- `csrf_token`, `logout_url` и выданные товары (`secrets`) скрыты при печати.
  Само значение возвращает `.get_secret_value()`.
- Успешные запросы библиотека в лог не пишет. Чтобы видеть каждый запрос, включите подробный лог
  только для неё: `logging.getLogger("aiofunpay").setLevel(logging.DEBUG)`.
- Не включайте уровень `DEBUG` для `httpx` и `httpcore`: они могут записать cookie в лог.
- Чатов и отправки сообщений в версии 0.1 нет, они запланированы на 0.2.
- Библиотека рассчитана на API версии 0.4. Он ещё развивается и может измениться.

## Как устроено внутри

| Файл | За что отвечает |
|---|---|
| `client.py` | `FunPayClient`: всё, что вы вызываете |
| `transport.py` | запросы, cookie, проверка ответов, повторы |
| `backoff.py` | паузы после ошибок |
| `runner.py` | вопрос «есть ли новое?» |
| `events.py` | чтение ленты событий |
| `storage.py` | место в ленте между запусками |
| `models/` | описание данных FunPay |
| `errors.py` | виды ошибок |

- **Почему asyncio.** Пока один запрос ждёт ответа, остальной код продолжает работать.
- **Как приходят события.** FunPay не присылает их сам, поэтому библиотека регулярно задаёт
  короткий вопрос «есть ли новое?» и читает ленту, только если ответ «да».
- **Почему запросы идут по одному.** Так пауза после ошибки действует на все запросы сразу,
  а cookie всегда свежие.

## Разработка

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,examples]"
```

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Тесты используют вымышленные ответы: настоящий аккаунт и интернет им не нужны.

## Лицензия

[MIT](LICENSE)
