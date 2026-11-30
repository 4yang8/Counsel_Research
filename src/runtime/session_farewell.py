"""Surface forms of session leave-taking used by the everyday-language variants."""
import re

# Require the end of a spoken clause. Reported speech such as '다음에 봬요'라고
# 했어요 and ordinary plans such as '내일 병원에 갈게요' can occur mid-session.
_SIGN_OFF = re.compile(
    r'(?:다음에\s*(?:뵐게요|봬요)|(?:편하게|잘)\s*가세요|안녕히\s*(?:계세요|가세요)|'
    r'이만\s*마치(?:죠|겠습니다|도록\s*(?:할게요|하겠습니다))|'
    r'오늘(?:은)?\s*여기까지\s*(?:할게요|하죠|하겠습니다))(?=\s*(?:$|[.!?…]))'
)
_LEAVING = re.compile(r'(?:^|[.!?…,]\s*)\s*(?:(?:네|그럼|그러면|저는|저|먼저|이제|이만)[,\s]+)*갈게요(?=\s*(?:$|[.!?…]))')


def check_early_goodbye(text):
    if _SIGN_OFF.search(text) or _LEAVING.search(text):
        raise ValueError('회기 막바지 전입니다. 작별 인사 대신 현재 다룰 수 있는 생활 장면이나 주제의 범위를 말하세요.')
