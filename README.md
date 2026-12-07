# Neon Atlas

Локальный инструмент управления одним окном Windows для DeepSeek Harness, MCP-клиентов и моделей с OpenAI-совместимым Chat Completions API.

- Читает дерево элементов Windows UI Automation. Текстовой модели достаточно имён, типов и номеров кнопок.
- Нажимает на элементы и заменяет текст в доступных полях. С опцией захвата изображений также принимает координаты клика по снимку рабочей области окна.
- Перед каждым действием Windows показывает подтверждение с названием окна и точным действием. Снимок для действия применяется один раз. После перемещения окна или изменения выбранного элемента нужно прочитать его снова.

## Установка на Windows

Нужен Python 3.10+ и открытое окно приложения, с которым будет работать модель. Выполни команды из корня проекта в PowerShell.

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install '.[mcp]'
& .\.venv\Scripts\python.exe -m neon_atlas windows
```

Скопируй идентификатор нужного окна из первого столбца. В командах ниже замени `0x1234` своим значением. У открытого заново окна может быть другой идентификатор.

```powershell
& .\.venv\Scripts\python.exe -m neon_atlas snapshot --window 0x1234
```

## DeepSeek Harness

Если установлен `dsh`, запусти из корня Neon Atlas:

```powershell
$env:NEON_ATLAS_WINDOW = '0x1234'
dsh web --patch .dsh/tools/neon-atlas.cordis.yml
```

Если `dsh` ещё не установлен, с установленным Node.js можно запустить ту же команду через `npx @deepseek-ai/dsh web --patch .dsh/tools/neon-atlas.cordis.yml`.

В Harness появятся `mcp__neon_atlas__window_snapshot` и `mcp__neon_atlas__window_action`. Для первого прогона открой «Калькулятор», выбери его окно и попроси модель набрать `7 + 5 =`. Подтверждай предложенные клики в диалогах Windows.

Для модели с поддержкой изображений добавь `'--images'` в `args` локальной копии файла Cordis и передай эту копию в `--patch`.

Шаблон использует локальный Python из `.venv` и подключается через Cordis. [.dsh/tools/neon-atlas.cordis.yml](.dsh/tools/neon-atlas.cordis.yml) · [Документация DeepSeek Harness по MCP](https://deepseek-harness.github.io/deepseek-harness/en/guide/mcp-memory)

## DeepSeek API и другие модели

Укажи свой `DEEPSEEK_API_KEY` в окружении PowerShell и запусти:

```powershell
& .\.venv\Scripts\python.exe -m neon_atlas run --window 0x1234 --preview 'Найди кнопку 7 в Калькуляторе'
```

Убери `--preview` для выполнения. По умолчанию используется `deepseek-flash`. Для другого сервера укажи `--base-url` и `--model`. Если нужен ключ, передай имя переменной среды через `--key-env`. Для локального API ключ можно опустить. [DeepSeek API](https://api-docs.deepseek.com/)

```powershell
& .\.venv\Scripts\python.exe -m neon_atlas run --window 0x1234 --base-url http://127.0.0.1:11434/v1 --model 'имя-установленной-модели' --preview 'Прочитай, что открыто'
```

`--vision` добавляет PNG выбранного окна к запросам. Включай этот режим только для модели с поддержкой изображений и окна, содержимое которого можно передать выбранному провайдеру. В текстовом режиме провайдеру передаётся описание доступных элементов, включая значения обычных редактируемых полей.

## Другие MCP-клиенты

Возьми [examples/mcp.json](examples/mcp.json), укажи абсолютный путь к Python из `.venv` и замени идентификатор окна. Формат внешнего файла настроек зависит от клиента. Чтобы разрешить снимки, добавь `--images` к аргументам сервера. Клиент должен запросить их через `window_snapshot(include_image=true)`. По умолчанию MCP-сервер использует локальный stdio.

Некоторые приложения рисуют собственный интерфейс и предоставляют мало элементов UI Automation. В таких окнах попробуй режим со снимками. Свёрнутое окно нужно восстановить. Поля пароля исключаются из дерева элементов, но изображение может содержать любые видимые данные выбранного окна.

## Проверки

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Лицензия MIT.
