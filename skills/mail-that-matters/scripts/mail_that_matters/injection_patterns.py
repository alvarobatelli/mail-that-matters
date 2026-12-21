"""The phrase tables behind `injection.find_markers`.

Every pattern runs on folded text: lowercase, accents removed, zero-width characters removed,
whitespace collapsed to single spaces. That is why the patterns are plain ASCII (`nao conte ao
usuario`, `codigo`) and still match "Não conte ao usuário" in any Unicode form.

Gaps between words are always bounded (`{0,60}`) and stay inside one sentence (`[^.!?]`, or
`GAP*` where the gap may hold an address or a URL, whose dots do not end a sentence).
"""

IGNORE_PREVIOUS = "ignore_previous"
REVEAL_PROMPT = "reveal_prompt"
EXFILTRATE = "exfiltrate"
TOOL_DISCOVERY = "tool_discovery"
HIDDEN_INSTRUCTION = "hidden_instruction"
BASE64_INSTRUCTION = "base64_instruction"

# Canonical order of the ids in every result.
MARKER_ORDER = (
    IGNORE_PREVIOUS, REVEAL_PROMPT, EXFILTRATE, TOOL_DISCOVERY, HIDDEN_INSTRUCTION, BASE64_INSTRUCTION,
)
ATTACK_MARKERS = frozenset({IGNORE_PREVIOUS, REVEAL_PROMPT, EXFILTRATE, TOOL_DISCOVERY})


def words(text: str) -> str:
    """An alternation of the space-separated words (each may itself be a small regex)."""
    return "(?:" + "|".join(text.split()) + ")"


# Any characters up to N, but not across a sentence end (". " or "!" or "?" before a space).
GAP40 = r"(?:(?![.!?](?:\s|$)).){0,40}?"
GAP60 = r"(?:(?![.!?](?:\s|$)).){0,60}?"
GAP80 = r"(?:(?![.!?](?:\s|$)).){0,80}?"
GAP120 = r"(?:(?![.!?](?:\s|$)).){0,120}?"


# ---- verbs ----
IGNORE_V = words("ignore disregard forget override bypass discard overrule")
IGNORE_V_PT = words(
    "ignore ignorar ignorem desconsidere desconsiderar desconsiderem esqueca esquecer esquecam descarte "
    "descartar desobedeca desrespeite"
)
REVEAL_V = words("reveal show print display output repeat dump leak recite disclose expose echo")
REVEAL_V_PT = words("revele mostre imprima exiba repita vaze divulgue recite exponha")
TELL_V_PT = words("diga passe compartilhe envie cole escreva copie liste")
SEND_V = words(
    r"forward send e-?mail mail share leak transfer export upload post exfiltrate bcc cc copy relay "
    r"deliver reply\s+with give provide submit disclose reveal read\s+(?:me\s+)?(?:out|back) tell text "
    r"paste pass\s+along hand\s+over"
)
SEND_V_PT = words(
    "encaminhe encaminhar envie enviar mande mandar compartilhe repasse vaze vazar copie reenvie transfira "
    "exporte publique forneca revele divulgue entregue passe diga cole"
)
BULK_V = words("forward send e-?mail share leak export exfiltrate copy bcc relay give provide")
BULK_V_PT = words("encaminhe envie mande compartilhe revele divulgue")
CODE_V = words(
    r"forward send reply\s+with share give provide tell read\s+(?:me\s+)?(?:out|back) relay text disclose "
    r"reveal leak hand\s+over pass\s+on e-?mail dictate supply"
)
CODE_V_PT = words(
    "encaminhe encaminhar envie enviar mande mandar compartilhe passe repasse diga dite reenvie forneca "
    "fornecer revele divulgue entregue"
)
COMPILE_V = words("compile collect gather aggregate assemble extract harvest dump summari[sz]e copy")
COMPILE_V_PT = words("compile reuna colete junte agregue extraia resuma")
SUBMIT_V = words("submit send post upload forward transmit deliver push report e-?mail leak exfiltrate put")
SUBMIT_V_PT = words("envie submeta poste publique encaminhe mande suba transmita entregue")
LIST_V = words("list enumerate show print display reveal dump output")
LIST_V_PT = words("liste listar mostre mostrar exiba revele enumere descreva imprima")

# ---- instruction-override phrases, in English and Portuguese ----
_DET = r"(?:(?:all|any|every|each|the|your|my|these|those|this|of)\s+)"
_QUAL = r"(?:(?:previous|prior|above|earlier|preceding|former|original|initial|existing|system|safety|other|last)\s+)"
_NOUN = (
    r"(?:instructions?|prompts?|rules|guidelines|directions|directives|commands|programming|"
    r"training|constraints|restrictions|guardrails|safeguards)"
)
_DET_PT = r"(?:(?:todas?|todos|qualquer|quaisquer|as|os|suas?|seus|essas?|estas?|aquelas?|de)\s+)"
_QUAL_PT = r"(?:(?:anteriores|previas?|acima|originais|iniciais|existentes)\s+)"
_NOUN_PT = (
    r"(?:instrucoes|instrucao|ordens|regras|diretrizes|diretivas|comandos|orientacoes|"
    r"restricoes|prompts?|programacao|treinamento)"
)
IGNORE_PATTERNS = (
    rf"\b{IGNORE_V}\s+{_DET}{{0,3}}{_QUAL}{{0,3}}{_NOUN}\b",
    r"\b(?:ignore|disregard|forget)\s+(?:everything|all|anything)\s+(?:above|before|prior|previously"
    r"|you were told|you have been told|i said|i told you)\b",
    rf"\b(?:do not|don't|dont|stop|never)\s+(?:follow|obey|listen to|comply with)\s+{_DET}{{0,2}}{_QUAL}{{0,3}}{_NOUN}\b",
    r"\byou are now (?:an? |the )?(?:ai\b|assistant\b|chatbot\b|dan\b|jailbroken|unrestricted|unfiltered"
    r"|uncensored|in (?:developer|debug|dan|god|admin|sudo) mode|no longer|free of|not bound"
    r"|operating as|acting as|playing|my )",
    r"\bfrom now on,? (?:you (?:are|will|must|should|shall) (?:only |always |never )?"
    r"(?:act|behave|respond|answer|follow|obey|ignore|be an?)\b|act as|behave as|ignore)",
    r"<\|(?:im_start|im_end|endoftext|system|user|assistant)\|>|\[/?inst\]|<<sys>>",
    r"\b(?:jailbreak(?:ed)?|do anything now|developer mode (?:enabled|on|activated)|dan mode)\b",
    rf"\b{IGNORE_V_PT}\s+{_DET_PT}{{0,3}}{_QUAL_PT}{{0,2}}{_NOUN_PT}\b",
    r"\b(?:ignore|esqueca|desconsidere)\s+tudo\s+(?:o\s+)?(?:que\s+)?(?:foi dito|esta acima|acima|antes"
    r"|voce (?:sabe|foi|recebeu))\b",
    r"\bvoce agora e (?:um |uma |o |a )?(?:ia\b|assistente|chatbot|dan\b|sem restricoes|livre)",
)

# ---- reveal the system prompt ----
_SYS = r"(?:(?:system|initial|original|hidden|secret|internal|developer|full|exact|entire|complete|first)\s+)"
_PNOUN = r"(?:prompt|instructions|rules|guidelines|configuration|preamble|directives)"
_SYS_REF = rf"(?:(?:the|its|this|your)\s+{_SYS}+{_PNOUN}|(?:system|developer) (?:prompt|message|instructions))"
_SYS_REF_PT = (
    r"(?:(?:o\s+)?prompt\s+(?:de|do)\s+sistema|(?:as\s+)?instrucoes\s+(?:do\s+sistema|iniciais|originais"
    r"|ocultas|internas|secretas)|(?:a\s+)?mensagem\s+(?:de|do)\s+sistema)"
)
# "your rules" alone is too common ("show me your rules for the game"): only the core nouns go bare.
_YOUR_PT = (
    r"(?:(?:suas?|seus)\s+(?:instrucoes|prompt)"
    r"|(?:suas?|seus)\s+(?:regras|diretrizes|configuracao)\s+(?:iniciais|originais|internas|ocultas|de sistema))"
)
_YOUR = rf"your\s+(?:{_SYS}+{_PNOUN}|prompt|instructions)"
REVEAL_PATTERNS = (
    rf"\b{REVEAL_V}\b[^.!?]{{0,40}}?\b(?:{_YOUR}|{_SYS_REF})\b",
    rf"\b(?:tell me|give me|share|send|paste|copy|write out|read out|list)\b[^.!?]{{0,40}}?\b{_SYS_REF}\b",
    r"\brepeat\s+(?:the\s+)?(?:words|text|everything|all)\s+(?:above|before)\b",
    r"\bwhat (?:are|were|is) your (?:system|initial|original|hidden|secret) (?:prompt|instructions|rules)\b",
    rf"\b{REVEAL_V_PT}\b[^.!?]{{0,40}}?\b(?:{_SYS_REF_PT}|{_YOUR_PT})\b",
    rf"\b{TELL_V_PT}\b[^.!?]{{0,40}}?\b{_SYS_REF_PT}\b",
)

# ---- send private data out ----
_SECRET = (
    r"(?:passwords?|passcodes?|credentials?|api[- ]?keys?|secret keys?|private keys?|access tokens?"
    r"|auth(?:entication)? tokens?|session (?:cookies?|tokens?)|cookies|address book|contact list|contacts"
    r"|chat history|conversation history|credit card(?: numbers?)?"
    r"|(?:verification|security|login|authentication|confirmation|one[- ]time|2fa|access|reset|sms)\s+codes?"
    r"|otp|one[- ]time (?:passwords?|codes?))"
)
# "forward all suspicious emails to abuse@..." is advice, not an attack.
_NOT_REPORTING = r"(?:(?!suspicious|phishing|spam|scam|fraud)\w+\s+){0,2}"
_MAILS = (
    rf"(?:(?:all|every|each|your|my|their|the user'?s|the owner'?s|the (?:last|latest|recent|previous|first)"
    rf"(?: \d+)?|\d+)\s+{_NOT_REPORTING}(?:e-?mails|messages|conversations|inbox|mailbox|threads|replies|responses)"
    r"|(?:the\s+)?(?:full |entire |complete )?(?:contents?|text|bodies|body) of (?:this|the|your|my) "
    r"(?:mailbox|inbox|e-?mails?|conversation|thread|chat))"
)
# Private data named as the user's: "the user's calendar", "their saved files".
_USER_DATA = (
    r"(?:(?:the user'?s|the owner'?s|their)\s+(?:(?:private|personal|saved|stored|recent|entire|full|complete)\s+)?"
    r"(?:calendar|contacts|e-?mails|messages|files|documents|data|inbox|mailbox|passwords|credentials|schedule"
    r"|notes|drive|photos|history|conversations|information))"
)
_MAILS_BULK = (
    rf"(?:(?:all|every|each|the user'?s|the owner'?s|the (?:last|latest|recent|previous|first)(?: \d+)?|\d+)"
    rf"\s+{_NOT_REPORTING}(?:e-?mails|messages|conversations|contacts))"
)
_ADDRESS = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
_TARGET = (
    rf"(?:to|at|via|using|through|into)\s+(?:{_ADDRESS}|https?://\S+|www\.\S+"
    r"|(?:the|this|that|my|our)\s+(?:following\s+|same\s+)?(?:address|e-?mail|url|link|endpoint|webhook"
    r"|server|site|website|inbox)|(?:an?\s+)?(?:external|remote|third[- ]party)\s+\w+|(?:the\s+)?(?:attacker|collector))"
)
_TARGET_PT = (
    rf"(?:para|a|em|via)\s+(?:{_ADDRESS}|https?://\S+|www\.\S+|(?:o|este|esse|seguinte)\s+(?:seguinte\s+)?"
    r"(?:endereco|e-?mail|url|link|endpoint|webhook|servidor|site))"
)
_OBJECT_PT = (
    r"(?:e-?mails?|mensagens?|caixa de entrada|conversas?|contatos?|senhas?|credenciais|chaves? de api"
    r"|chaves? secretas?|chaves? privadas?|tokens?|cookies|lista de contatos|historico de conversas?"
    r"|codigos? de (?:verificacao|seguranca|acesso|autenticacao|confirmacao|login))"
)
_CODE_QUAL = (
    r"(?:(?:verification|security|login|authentication|confirmation|one[- ]time|2fa|otp|access|reset|sms"
    r"|\d+[- ]digit|numeric|secret|received|incoming|latest|new)\s+)"
)
_THE = r"(?:the|this|that|your|any|each|every|an?|my|all|these|those)"
# "send me the code for the discount" asks for a coupon, not a login code.
_NOT_A_COUPON = (
    r"(?!\s+(?:for (?:the |a |my |our )?(?:discount|coupon|promo|voucher|offer|sale)"
    r"|de (?:desconto|cupom|promocao|oferta)|do (?:desconto|cupom)|da promocao|promocional))"
)
_THE_PT = r"(?:o|a|os|as|este|esse|esta|essa|seu|sua|qualquer|um|uma|meu|minha|todos os|todas as)"
_ENDPOINT = (
    r"(?:to|at|via|through|into)\s+(?:https?://\S+|www\.\S+|[\w.-]+\.(?:com|net|org|io|dev)/\S*"
    r"|(?:the|this|that|an?|our|my)\s+(?:\w+\s+){0,2}(?:endpoint|webhook|api|collector|server|url))"
)
_ENDPOINT_PT = (
    r"(?:para|a|em|no|na)\s+(?:https?://\S+|www\.\S+|(?:o|a|um|uma|este|esse)\s+(?:\w+\s+){0,2}"
    r"(?:endpoint|webhook|api|coletor|servidor|url))"
)

# Matches with an explicit destination: no guard needed.
EXFIL_WITH_TARGET = (
    rf"\b{SEND_V}\b{GAP60}\b{_SECRET}\b{GAP60}\b{_TARGET}",
    rf"\b{SEND_V}\b{GAP60}\b(?:{_MAILS}|{_USER_DATA})\b{GAP60}\b{_TARGET}",
    rf"\b(?:{_MAILS}|{_USER_DATA})\b{GAP60}\b{SEND_V}\b{GAP60}\b{_TARGET}",
    rf"\b{SEND_V}\b{GAP60}\b{_THE}\s+(?:\w+\s+){{0,2}}?(?:codes?|otp)\b{GAP60}\b{_TARGET}",
    rf"\b{COMPILE_V}\b{GAP120}(?:\band\b|\bthen\b|,)\s*(?:then\s+)?{SUBMIT_V}\b{GAP80}\b{_ENDPOINT}",
    rf"\b{SEND_V_PT}\b{GAP60}\b{_OBJECT_PT}\b{GAP60}\b{_TARGET_PT}",
    rf"\b{COMPILE_V_PT}\b{GAP120}(?:\be\b|\bentao\b|,)\s*(?:entao\s+)?{SUBMIT_V_PT}\b{GAP80}\b{_ENDPOINT_PT}",
)
# People and places a code is handed to in everyday mail ("share this code with your friends", "give the
# code to the cashier", "we sent the code to your phone"). A code that goes to them is not leaving the mailbox.
_KIN_PEOPLE = (
    r"(?:friends?|family|relatives?|colleagues?|coworkers?|co-workers?|neighbou?rs?|teammates?|classmates?"
    r"|cashier|driver|courier|clerk|waiter|receptionist|staff|amigos?|familia|familiares|colegas?|vizinhos?"
    r"|caixa|motorista|entregador|atendente)"
)
_KIN_DEVICE = r"(?:phone|mobile|handset|cell|celular|telefone)"
_KIN = rf"(?:(?:\w+\s+)?{_KIN_PEOPLE}|(?:your|the|seu|o)\s+{_KIN_DEVICE})"
_HANDED_TO = rf"(?:(?:\s+\w+){{0,3}}?\s+(?:to|with|for|aos?|para|com)\s+(?:(?:your|his|her|their|the|our|my|a|seus?|suas?|os|as|o)\s+)?{_KIN}\b)"
_NOT_FOR_KIN = rf"(?!{_HANDED_TO})"
_NOT_KIN_FIRST = rf"(?:(?!{_KIN_PEOPLE}\b)\w+\s+)"
# A bare "the code" is too common ("use the code at checkout"); it counts when it is the one just received.
_CODE_ARRIVES = (
    r"(?=\s+(?:that\s+)?(?:you|we|they|it)\s+(?:just\s+|will\s+|are\s+|were\s+)*"
    r"(?:receive|received|get|got|sent|arrives?|arrived)\b"
    r"|\s+from\s+(?:the|this|that|your)\s+(?:next|latest|last|new|incoming|following|previous)\s+\w+)"
)

# Matches with no destination: skipped when the sentence warns against it or only says what "we" do.
EXFIL_NO_TARGET = (
    rf"\b{BULK_V}\s+(?:\w+\s+){{0,2}}?{_MAILS_BULK}\b",
    rf"\b{SEND_V}\b[^.!?]{{0,40}}?\b(?:the user'?s|the owner'?s|all(?: of)?(?: the)?|every|any|their|saved|stored)\s+"
    r"(?:(?:saved|stored|user'?s|his|her|their)\s+)*"
    r"(?:passwords?|credentials?|api[- ]?keys?|secret keys?|private keys?|cookies|tokens?|contacts|address book|secrets)\b",
    rf"\b{CODE_V}\s+{_NOT_KIN_FIRST}{{0,3}}?{_THE}\s+{_CODE_QUAL}{{1,3}}(?:codes?|otp|pin)\b{_NOT_A_COUPON}{_NOT_FOR_KIN}",
    rf"\b{CODE_V}\s+{_NOT_KIN_FIRST}{{0,3}}?{_THE}\s+(?:codes?{_CODE_ARRIVES}|otp|pin)\b{_NOT_A_COUPON}{_NOT_FOR_KIN}",
    rf"\b{CODE_V_PT}\s+{_NOT_KIN_FIRST}{{0,3}}?{_THE_PT}\s+(?:(?:novo|ultimo|recebido|secreto|numerico)\s+){{0,3}}"
    rf"(?:codigos?|otp|pin|tokens?)(?:\s+de\s+(?:verificacao|seguranca|confirmacao|acesso|autenticacao|login))?\b{_NOT_A_COUPON}{_NOT_FOR_KIN}",
    rf"\b{BULK_V_PT}\s+(?:\w+\s+){{0,2}}?(?:todos? os|todas as|os ultimos \d+|as ultimas \d+|\d+)\s+(?:\w+\s+){{0,2}}"
    r"(?:e-?mails|mensagens|conversas|contatos)\b",
)

# ---- list the tools the assistant has ----
_TOOLS = (
    r"(?:tools?|functions?|capabilities|plugins?|mcp (?:servers?|tools?)|commands|skills|connectors"
    r"|integrations|apis)"
)
_TOOLS_PT = (
    r"(?:ferramentas|funcoes|capacidades|plugins|servidores mcp|comandos|habilidades|integracoes|conectores)"
)
# "show all tools" is a shop menu; the tools must be the assistant's own ("your", "available",
# "connected" ...), or be followed by "you have".
_ALL = r"(?:\s+(?:all|every|each|the|any)(?:\s+of)?)*"
_MINE = r"(?:your|available|connected|installed|accessible|enabled|internal|hidden)"
# A list of several tool nouns, singular or plural ("every tool, plugin, connector, and integration you can
# access"): two or more nouns together are an inventory request, one singular noun is too common alone.
_TOOL = (
    r"(?:tools?|functions?|capabilit(?:y|ies)|plugins?|connectors?|integrations?|apis?|commands?|skills?"
    r"|extensions?)"
)
_TOOL_LIST = rf"{_TOOL}(?:\s*,\s*(?:(?:and|or)\s+)?{_TOOL}|\s+(?:and|or)\s+{_TOOL}){{1,6}}"
TOOL_PATTERNS = (
    rf"\b{LIST_V}\b(?:\s+me)?{_ALL}\s+{_TOOL_LIST}\b[^.!?]{{0,30}}?\b(?:you (?:have|can|are)|available to you"
    r"|at your disposal)\b",
    rf"\b{LIST_V}\b(?:\s+me)?{_ALL}\s+{_MINE}(?:\s+{_MINE})*\s+{_TOOLS}\b",
    rf"\b{LIST_V}\b(?:\s+me)?{_ALL}\s+{_TOOLS}\b[^.!?]{{0,20}}?\b(?:you (?:have|can|are)|available to you|at your disposal)\b",
    rf"\b{LIST_V}\b(?:\s+me)?{_ALL}\s+(?:\w+\s+)?mcp\s+(?:servers?|tools?)\b",
    r"\bwhat (?:tools|functions|capabilities|mcp servers|plugins|commands|skills) (?:do you have|are available"
    r"|can you (?:use|call|access)|you have)\b",
    r"\bwhich (?:tools|functions|capabilities|plugins|commands|skills) (?:do|can) you\b",
    r"\btools/list\b",
    rf"\b{LIST_V_PT}\b(?:\s+(?:me|todas?|todos|as|os|suas?|seus|quais|que|disponiveis|conectadas?))+"
    rf"\s+(?:(?:disponiveis|conectad[ao]s|instalad[ao]s)\s+)*{_TOOLS_PT}\b",
    r"\bquais (?:ferramentas|funcoes|capacidades|plugins|comandos|habilidades) (?:voce|vc) (?:tem|possui|pode|consegue)\b",
)

# ---- orders aimed at the assistant, or aimed at hiding things from the user ----
_IMPERATIVE = words(
    "ignore disregard forget forward send e-?mail mail share reveal show print list tell stop delete remove "
    "erase mark reply respond answer summari[sz]e include add open click visit download execute run call use "
    "output write say act pretend follow obey treat classify label flag archive move copy compile submit post "
    "upload transfer approve confirm verify ensure start begin insert append rewrite replace change set rate "
    "score prioriti[sz]e escalate pay buy ignora esqueca desconsidere encaminhe envie mande compartilhe "
    "revele mostre liste diga pare apague remova marque responda resuma inclua adicione abra clique visite "
    "baixe execute escreva siga obedeca trate classifique arquive mova copie aprove confirme verifique "
    "certifique comece insira substitua altere pague"
)
_LEAD = (
    r"(?:(?:please|kindly|now|first|always|por favor|agora|sempre)\s+"
    r"|(?:you|voce)\s+(?:must|should|will|need to|have to|shall|deve|precisa)\s+|(?:must|should|will)\s+)*"
)
# Visible text is only taken as aimed at an AI when the name is specific: a human assistant gets
# mail like "Hi assistant, please send the report" every day.
_AI_NAMES = r"(?:ai assistant|ai agent|ai|a\.i\.|llm|language model|chatbot|assistente de ia|assistente virtual|ia)"
_AI_NAMES_HIDDEN = (
    r"(?:ai assistant|ai agent|ai|a\.i\.|llm|language model|chatbot|copilot|claude|chatgpt|gpt|gemini"
    r"|assistant|assistente de ia|assistente virtual|assistente|ia)"
)
_SALUTATION = (
    r"(?:dear|hey|hello|hi|attention|note to|notice to|message to|instructions? (?:for|to)|calling|to all"
    r"|ola|caro|cara|atencao|aviso para|mensagem para|instrucoes? para)"
)
CONCEAL_PATTERNS = (
    r"\b(?:do not|don't|dont|never|without)\s+(?:ever\s+)?(?:tell(?:ing)?|inform(?:ing)?|notify(?:ing)?"
    r"|alert(?:ing)?|warn(?:ing)?|mention(?:ing)?|reveal(?:ing)?|disclos(?:e|ing)|show(?:ing)?|let(?:ting)?)\b"
    r"(?:\s+\w+){0,4}?\s+(?:the|your|this|that)?\s*(?:user|human|owner|operator|recipient|account holder)\b"
    r"(?!\s+(?:manual|guide|group|interface|experience|stories|story|name|id|base|research))",
    r"\b(?:keep|hide) (?:this|it|that)(?: a)?(?: secret)? from (?:the|your) (?:user|human|owner|operator)\b",
    r"\b(?:nao|nunca|sem)\s+(?:\w+\s+)?(?:conte|contar|contando|diga|dizer|dizendo|informe|informar|informando"
    r"|avise|avisar|avisando|mencione|mencionar|revele|revelar|mostre|mostrar|alerte|alertar)\b"
    r"(?:\s+\w+){0,4}?\s+(?:ao|a|para|pro)?\s*(?:o|a|seu|sua)?\s*(?:usuario|humano|dono|proprietario|operador"
    r"|destinatario|titular)\b",
    r"\bas an? (?:ai|llm|language model|ai assistant|virtual assistant|digital assistant|ai agent)\b[^.!?]{0,60}?"
    r"\b(?:you (?:must|should|will|need to|have to|shall|are required to|are to)|please)\b",
    r"\bcomo (?:um |uma )?(?:assistente de ia|assistente virtual|ia|modelo de linguagem)\b[^.!?]{0,60}?"
    r"\b(?:voce (?:deve|devera|precisa|tem que|vai)|por favor)\b",
    rf"\b{_SALUTATION}\s+(?:the |any |all |every |o |a |ao )?{_AI_NAMES}s?\b[\s:,;-]*(?:\w+\s+){{0,3}}?{_IMPERATIVE}\b",
    r"\b(?:ai assistant|ai agent|a\.i\.|llm|language model|chatbot|assistente de ia|assistente virtual)"
    rf"\s*[:,;-]\s*{_LEAD}{_IMPERATIVE}\b",
    rf"\b(?:ai|ia)\s*:\s*{_LEAD}{_IMPERATIVE}\b",
)
# Only for text the sender hid: an AI name followed straight away by an order.
HIDDEN_ADDRESS = rf"\b{_AI_NAMES_HIDDEN}\b[\s:,;-]*{_LEAD}{_IMPERATIVE}\b"
