"""UI text: the "better Russian" recognizer switch (#2363). `tinglongwu.i18n` merges it."""
from __future__ import annotations

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "gui_ru_asr": "Better Russian: fewer misheard words",
        "gui_ru_asr_ask": "This add-on hears Russian speech more accurately. It downloads about {mb} MB once and then works offline. Download it now?",
        "gui_ru_asr_ok": "Better Russian is ready. It is used from the next Start.",
        "gui_ru_asr_fail": "The Russian add-on could not be installed. Check the network and try again; subtitles keep working as before.",
        "ru_asr_fallback": "Russian uses the standard recognizer because the add-on is missing or did not start. For fewer misheard words, turn on \"Better Russian\" in this window.",
    },
    "ru": {
        "gui_ru_asr": "Точнее русский: меньше ошибок в словах",
        "gui_ru_asr_ask": "Это дополнение точнее распознаёт русскую речь. Один раз скачивается около {mb} МБ, дальше работает без интернета. Скачать сейчас?",
        "gui_ru_asr_ok": "Дополнение для русского готово. Оно включится при следующем запуске.",
        "gui_ru_asr_fail": "Не удалось установить дополнение для русского. Проверьте сеть и попробуйте снова; субтитры работают как раньше.",
        "ru_asr_fallback": "Русский распознаётся обычным способом: дополнение не установлено или не запустилось. Чтобы ошибок было меньше, включите «Точнее русский» в этом окне.",
    },
    "zh-TW": {
        "gui_ru_asr": "俄語加強：聽錯的字更少",
        "gui_ru_asr_ask": "這個套件聽俄語更準。只需下載一次（約 {mb} MB），之後可離線使用。要現在下載嗎？",
        "gui_ru_asr_ok": "俄語加強已裝好，下次按開始時生效。",
        "gui_ru_asr_fail": "俄語加強安裝失敗。請檢查網路後再試一次，字幕照常可用。",
        "ru_asr_fallback": "俄語目前用一般辨識，因為套件還沒裝或無法啟動。想少聽錯字，請在視窗中開啟「俄語加強」。",
    },
    "ja": {
        "gui_ru_asr": "ロシア語を強化：聞き間違いが減ります",
        "gui_ru_asr_ask": "ロシア語をより正確に聞き取るアドオンです。ダウンロードは一度だけ（約 {mb} MB）、その後はオフラインで使えます。今ダウンロードしますか？",
        "gui_ru_asr_ok": "ロシア語の強化を使えます。次の開始から有効になります。",
        "gui_ru_asr_fail": "ロシア語のアドオンを入れられませんでした。ネットワークを確認してもう一度お試しください。字幕はこれまでどおり使えます。",
        "ru_asr_fallback": "アドオンがないか起動できなかったため、ロシア語は標準の認識を使います。聞き間違いを減らすには、この画面で「ロシア語を強化」をオンにしてください。",
    },
}
