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
_QUOTED = re.compile(r'“[^”]*”|‘[^’]*’|"[^"]*"|\x27[^\x27]*\x27')
_SENDOFF = re.compile(
    r'(?:다녀\s*(?:오(?:세요|시길|십시오)|올게요)|(?<![가-힣])가\s*보세요|'
    r'하고\s*(?:오세요|올게요)|조심히\s*가세요|다음\s*주에\s*(?:뵐게요|봬요|봐요|만나요)|'
    r'잘\s*(?:자요|주무세요)|오늘(?:은|\s*(?:상담|회기)(?:은|는)?)?\s*여기까지'
    r'(?:\s*(?:할게요|하죠|하겠습니다|마치죠|마무리할게요))?)(?=\s*(?:$|[.!?…]))'
)
_BARE_CLOSING = re.compile(
    r'(?:(?:^|[.!?…,]\s*)\s*(?:(?:네|그럼|그러면|이제|일단)[,\s]+)*'
    r'(?:여기까지\s*(?:할게요|하죠|하겠습니다|로\s*(?:할게요|두겠습니다)|입니다|요)|'
    r'여기서\s*(?:멈추(?:겠습니다|겠어요|죠|요)|멈출게요|끝내(?:겠습니다|겠어요|죠|요)|끝낼게요)|'
    r'끝(?:났습니다|입니다))|오늘(?:은)?\s*여기까지도\s*괜찮(?:습니다|아요))(?=\s*(?:$|[.!?…]))'
)


def check_early_goodbye(text, *, include_sendoff=False, include_bare_closing=False):
    if _SIGN_OFF.search(text) or _LEAVING.search(text):
        raise ValueError('회기 막바지 전입니다. 작별 인사 대신 현재 다룰 수 있는 생활 장면이나 주제의 범위를 말하세요.')
    if include_sendoff and _SENDOFF.search(_QUOTED.sub('인용', text)):
        raise ValueError("회기가 진행 중입니다. 작별 인사나 외부 일정 배웅('하고 오세요/다녀오세요/가보세요/하고 올게요') 대신 현재 다룰 수 있는 생활 장면이나 감정을 이어 말하세요.")
    if include_bare_closing and _BARE_CLOSING.search(_QUOTED.sub('인용', text)):
        raise ValueError('회기가 진행 중입니다. 지금 주제를 내려놓을 수는 있지만 회기를 종료하지 말고, 공개 대화에서 다룰 수 있는 다른 생활 장면으로 이어 가세요.')
