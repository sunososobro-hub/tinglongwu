"""UI text: the "which languages do you want to understand" question (#2424). `tinglongwu.i18n` merges it."""
from __future__ import annotations

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "gui_listen_title": "Which languages do you mainly want to understand?",
        "gui_listen_note": "Pick one or more. Nothing is downloaded now. You can change this later in Settings.",
        "gui_listen_ok": "Save",
        "gui_listen_skip": "Skip",
        "gui_listen_fail": "The answer could not be saved. Try again, or skip for now.",
        "gui_listen_menu": "Languages I want to understand...",
    },
    "ru": {
        "gui_listen_title": "Какие языки вы в основном хотите понимать?",
        "gui_listen_note": "Выберите один или несколько. Сейчас ничего не скачивается. Изменить выбор можно позже в настройках.",
        "gui_listen_ok": "Сохранить",
        "gui_listen_skip": "Пропустить",
        "gui_listen_fail": "Не удалось сохранить ответ. Попробуйте ещё раз или пока пропустите.",
        "gui_listen_menu": "Языки, которые я хочу понимать...",
    },
    "zh-TW": {
        "gui_listen_title": "你主要想聽懂哪些語言？",
        "gui_listen_note": "可選一個或多個。現在不會下載任何東西，之後可在設定中修改。",
        "gui_listen_ok": "儲存",
        "gui_listen_skip": "略過",
        "gui_listen_fail": "無法儲存答案。請再試一次，或先略過。",
        "gui_listen_menu": "我想聽懂的語言...",
    },
    "ja": {
        "gui_listen_title": "主にどの言語を理解したいですか？",
        "gui_listen_note": "一つ以上選べます。今は何もダウンロードしません。あとで設定から変更できます。",
        "gui_listen_ok": "保存",
        "gui_listen_skip": "スキップ",
        "gui_listen_fail": "回答を保存できませんでした。もう一度試すか、今はスキップしてください。",
        "gui_listen_menu": "理解したい言語...",
    },
}
