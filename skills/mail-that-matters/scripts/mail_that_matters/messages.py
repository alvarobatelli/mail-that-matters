"""Sentences for the error codes and plain-language notes the commands report, in English and Portuguese.

Every sentence is fixed: never built from exception text, a server answer, a path or a password. A command that
wants to name something (an account, a file) passes it to `t` as a keyword, and only a bare name, never a path.
"""
import locale
import os

DEFAULT_LANG = "en"
LANGUAGES = ("en", "pt")
_GENERIC = {"en": "Something went wrong.", "pt": "Algo deu errado."}

MESSAGES: dict[str, dict[str, str]] = {
    # What the mail server said, in words a person can act on.
    "auth_failed": {
        "en": "The password was refused. If it is a Gmail or Yahoo app password, it may have been revoked or the "
              "account password changed: create a new app password and run accounts password-file.",
        "pt": "A senha foi recusada. Se for uma senha de app do Gmail ou do Yahoo, ela pode ter sido revogada ou a "
              "senha da conta mudou: crie uma nova senha de app e rode accounts password-file.",
    },
    "app_password_required": {
        "en": "This account needs an app password (2-step verification is on). Create one in the account's "
              "security settings.",
        "pt": "Esta conta precisa de uma senha de app (a verificação em duas etapas está ligada). Crie uma nas "
              "configurações de segurança da conta.",
    },
    "web_login_required": {
        "en": "The provider wants you to sign in on the web once to confirm it is you, then try again.",
        "pt": "O provedor quer que você entre pelo navegador uma vez para confirmar que é você; depois tente "
              "de novo.",
    },
    "blocked_by_admin": {
        "en": "Your organization blocks this kind of access. Ask the administrator to allow IMAP.",
        "pt": "Sua organização bloqueia este tipo de acesso. Peça ao administrador para liberar o IMAP.",
    },
    "host_not_found": {
        "en": "The server name was not found. Check the IMAP host or your connection.",
        "pt": "O nome do servidor não foi encontrado. Confira o host IMAP ou a sua conexão.",
    },
    "timeout": {
        "en": "The server did not answer in time.",
        "pt": "O servidor não respondeu a tempo.",
    },
    "tls_failed": {
        "en": "The secure connection failed (TLS). Check the date and time of this computer.",
        "pt": "A conexão segura falhou (TLS). Confira a data e a hora deste computador.",
    },
    "folder_missing": {
        "en": "A folder of this account does not exist on the server.",
        "pt": "Uma pasta desta conta não existe no servidor.",
    },
    "protocol": {
        "en": "The mail server answered in a way this tool does not understand.",
        "pt": "O servidor de e-mail respondeu de um jeito que esta ferramenta não entende.",
    },
    "unsupported_engine": {
        "en": "This account uses a mail engine this version does not support.",
        "pt": "Esta conta usa um motor de e-mail que esta versão não suporta.",
    },
    # Problems with the run itself.
    "account_busy": {
        "en": "Another run is using this account. Try again in a moment.",
        "pt": "Outra execução está usando esta conta. Tente de novo em instantes.",
    },
    "internal_error": {
        "en": "Something went wrong while reading this account.",
        "pt": "Algo deu errado ao ler esta conta.",
    },
    "usage": {
        "en": "The command was not used correctly ({detail}). Run it with --help to see how.",
        "pt": "O comando não foi usado corretamente ({detail}). Rode com --help para ver como.",
    },
    "usage_port": {
        "en": "--imap-port must be a whole number from 1 to 65535.",
        "pt": "--imap-port deve ser um número inteiro de 1 a 65535.",
    },
    "bad_ref": {
        "en": "That message reference is not well formed. Use a ref from the triage output.",
        "pt": "Essa referência de mensagem não está bem formada. Use uma ref da saída do triage.",
    },
    "message_not_found": {
        "en": "That message is no longer in the folder.",
        "pt": "Essa mensagem não está mais na pasta.",
    },
    "unknown_account": {
        "en": "That account is not set up.",
        "pt": "Essa conta não está configurada.",
    },
    "no_accounts": {
        "en": "No email account is set up yet.",
        "pt": "Nenhuma conta de e-mail foi configurada ainda.",
    },
    "config_error": {
        "en": "The configuration file cannot be read or saved. Run doctor, then fix or recreate the file.",
        "pt": "O arquivo de configuração não pôde ser lido nem salvo. Rode doctor e corrija ou recrie o arquivo.",
    },
    "file_error": {
        "en": "A list file (rules or important senders) cannot be read or written.",
        "pt": "Um arquivo de lista (regras ou remetentes importantes) não pôde ser lido nem gravado.",
    },
    "invalid_pack": {
        "en": "A rule pack is not valid. Run packs test to see which one.",
        "pt": "Um pacote de regras não é válido. Rode packs test para ver qual.",
    },
    "attacks_failed": {
        "en": "The attack battery did not pass. Run attacks score to see which check failed.",
        "pt": "A bateria de ataques não passou. Rode attacks score para ver qual verificação falhou.",
    },
    "attacks_corpus_missing": {
        "en": "The attack samples are not part of the installed skill, so the sample checks cannot run here. "
              "Run attacks score from a checkout of the repository.",
        "pt": "As amostras de ataque não fazem parte da skill instalada, então as verificações por amostra não rodam aqui. "
              "Rode attacks score a partir de um clone do repositório.",
    },
    "unknown_pack": {
        "en": "There is no pack with that name.",
        "pt": "Não existe pacote com esse nome.",
    },
    "no_packs": {
        "en": "No rule packs were found.",
        "pt": "Nenhum pacote de regras foi encontrado.",
    },
    "pack_examples_failed": {
        "en": "Some pack examples failed.",
        "pt": "Alguns exemplos dos pacotes falharam.",
    },
    "invalid_rule": {
        "en": "That rule is not valid.",
        "pt": "Essa regra não é válida.",
    },
    "no_such_rule": {
        "en": "There is no rule on that line.",
        "pt": "Não há regra nessa linha.",
    },
    "invalid_address": {
        "en": "That is not an address or @domain this tool can use.",
        "pt": "Isso não é um endereço nem um @domínio que esta ferramenta possa usar.",
    },
    # Setting up and removing accounts.
    "advanced_setup": {
        "en": "Outlook, Hotmail and Live accounts need an OAuth sign-in, which this version (v1) does not have. "
              "See the section 'Advanced setup' of the README for what you can do instead.",
        "pt": "Contas Outlook, Hotmail e Live precisam de login OAuth, que esta versão (v1) não tem. Veja a "
              "seção 'Advanced setup' do README para saber o que fazer.",
    },
    "imap_host_missing": {
        "en": "The IMAP host of this provider is not known. Add --imap-host with the server name from the "
              "provider's help page.",
        "pt": "O host IMAP deste provedor não é conhecido. Acrescente --imap-host com o nome do servidor da "
              "página de ajuda do provedor.",
    },
    "invalid_account_name": {
        "en": "That is not a usable account name. Use up to 64 letters, digits, dots, dashes and underscores.",
        "pt": "Esse não é um nome de conta utilizável. Use até 64 letras, dígitos, pontos, hífens e sublinhados.",
    },
    "invalid_email": {
        "en": "That is not an email address this tool can use.",
        "pt": "Esse não é um endereço de e-mail que esta ferramenta possa usar.",
    },
    "invalid_host": {
        "en": "That is not a server name this tool can use.",
        "pt": "Esse não é um nome de servidor que esta ferramenta possa usar.",
    },
    "account_exists": {
        "en": "An account with that name already exists. Remove it first, or choose another name.",
        "pt": "Já existe uma conta com esse nome. Remova-a primeiro ou escolha outro nome.",
    },
    "empty_password": {
        "en": "The password file is empty. Paste the password on the first line, save the file, then run "
              "accounts password-save again.",
        "pt": "O arquivo da senha está vazio. Cole a senha na primeira linha, salve o arquivo e rode "
              "accounts password-save de novo.",
    },
    "invalid_password": {
        "en": "The password must be one line of plain text. Check the first line of the file.",
        "pt": "A senha deve ser uma linha de texto simples. Confira a primeira linha do arquivo.",
    },
    "no_pending_file": {
        "en": "There is no password file for this account. Run accounts password-file first.",
        "pt": "Não há arquivo de senha para esta conta. Rode accounts password-file primeiro.",
    },
    # The optional Jev pass (`jev ...`).
    "jev_no_key": {
        "en": "No Jev key is saved yet. Run jev key-file, paste the key, then run jev key-save.",
        "pt": "Nenhuma chave do Jev foi guardada ainda. Rode jev key-file, cole a chave e rode jev key-save.",
    },
    "jev_key_refused": {
        "en": "The service refused the key, or the key has no credit left. Check that it is the right key, that it "
              "is still active and that it has credit, then run jev key-file and jev key-save with a new one.",
        "pt": "O serviço recusou a chave, ou a chave está sem crédito. Confira se é a chave certa, se ainda está "
              "ativa e se tem crédito, depois rode jev key-file e jev key-save com uma nova.",
    },
    "jev_rate_limited": {
        "en": "The service is busy or the key reached its limit. Try again in a moment.",
        "pt": "O serviço está ocupado ou a chave chegou ao limite. Tente de novo em instantes.",
    },
    "jev_timeout": {
        "en": "The service did not answer in time.",
        "pt": "O serviço não respondeu a tempo.",
    },
    "jev_bad_request": {
        "en": "The service did not accept the request. Check that the key belongs to the service it names.",
        "pt": "O serviço não aceitou o pedido. Confira se a chave é do serviço que ela indica.",
    },
    "jev_network": {
        "en": "The service could not be reached. Check your connection.",
        "pt": "Não foi possível falar com o serviço. Confira a sua conexão.",
    },
    "jev_bad_answer": {
        "en": "The service answered in a way this tool does not understand.",
        "pt": "O serviço respondeu de um jeito que esta ferramenta não entende.",
    },
    "jev_failed": {
        "en": "The Jev test failed.",
        "pt": "O teste do Jev falhou.",
    },
    "jev_test_ok": {
        "en": "ok: the service accepted the key and answered a made-up sample (no email was used).",
        "pt": "ok: o serviço aceitou a chave e respondeu a uma amostra inventada (nenhum e-mail foi usado).",
    },
    "jev_no_key_file": {
        "en": "There is no Jev key file. Run jev key-file first.",
        "pt": "Não há arquivo da chave do Jev. Rode jev key-file primeiro.",
    },
    "jev_empty_key": {
        "en": "The Jev key file is empty. Paste the key on the first line, save the file, then run jev key-save "
              "again.",
        "pt": "O arquivo da chave do Jev está vazio. Cole a chave na primeira linha, salve o arquivo e rode "
              "jev key-save de novo.",
    },
    "jev_invalid_key": {
        "en": "The Jev key must be one line of plain text. Check the first line of the file.",
        "pt": "A chave do Jev deve ser uma linha de texto simples. Confira a primeira linha do arquivo.",
    },
    "jev_key_file_next": {
        "en": "Open the file, paste the Jev key on the first line, save it, close the editor, then run jev key-save. "
              "Never paste the key in the chat.",
        "pt": "Abra o arquivo, cole a chave do Jev na primeira linha, salve, feche o editor e rode jev key-save. "
              "Nunca cole a chave no chat.",
    },
    "jev_key_plain_file": {
        "en": "No system password store was available, so the Jev key sits in a private file of this tool.",
        "pt": "Nenhum cofre de senhas do sistema estava disponível, então a chave do Jev ficou em um arquivo "
              "privado desta ferramenta.",
    },
    "jev_forget_all": {
        "en": "--forget-key turns Jev off in every account, so it cannot be combined with --account.",
        "pt": "--forget-key desliga o Jev em todas as contas, então não pode ser usado junto com --account.",
    },
    "jev_leaves_domain": {
        "en": "the domain of the sender (never the address or the display name)",
        "pt": "o domínio do remetente (nunca o endereço nem o nome de exibição)",
    },
    "jev_leaves_subject": {
        "en": "the subject, with codes, reset links, addresses, phone numbers and full links removed",
        "pt": "o assunto, sem códigos, links de redefinição, endereços, telefones e links completos",
    },
    "jev_leaves_excerpt": {
        "en": "an excerpt of the visible text, up to {chars} characters, cleaned the same way and without quoted "
              "earlier messages",
        "pt": "um trecho do texto visível, de até {chars} caracteres, limpo do mesmo jeito e sem mensagens "
              "anteriores citadas",
    },
    "jev_leaves_flags": {
        "en": "a few flags worked out here: sent directly to you, a reply to you, and, for a notice that was set "
              "aside, why it was set aside",
        "pt": "algumas marcas calculadas aqui: enviado direto para você, resposta a você e, num aviso deixado de "
              "lado, o motivo de ele ter ficado de lado",
    },
    "jev_never_leaves": {
        "en": "Never sent: email addresses, phone numbers, attachments, full headers, earlier emails, the account "
              "name or the message reference.",
        "pt": "Nunca enviado: endereços de e-mail, telefones, anexos, cabeçalhos completos, e-mails anteriores, o "
              "nome da conta ou a referência da mensagem.",
    },
    "jev_preview_note": {
        "en": "Jev is optional and paid by use with your own key. It only raises a message or adds an alert; it "
              "never hides mail or clears a local alert. Price: US$ {price} per million input tokens from "
              "{from_date} (output is free). At most {cap} requests per run. Nothing changes until you run the "
              "confirm command.",
        "pt": "O Jev é opcional e pago por uso, com a sua própria chave. Ele só sobe uma mensagem ou acrescenta "
              "um alerta; nunca esconde e-mail nem tira um alerta local. Preço: US$ {price} por milhão de "
              "tokens de entrada a partir de {from_date} (a saída é grátis). No máximo {cap} pedidos por rodada. "
              "Nada muda até você rodar o comando de confirmação.",
    },
    "unsafe_path": {
        "en": "A folder of this tool is a link to somewhere else, so nothing was written or deleted there.",
        "pt": "Uma pasta desta ferramenta é um atalho para outro lugar, então nada foi gravado nem apagado lá.",
    },
    "test_failed": {
        "en": "At least one account did not pass the test. See the results.",
        "pt": "Pelo menos uma conta não passou no teste. Veja os resultados.",
    },
    "uninstall_incomplete": {
        "en": "Some files could not be deleted. Close any program that uses them and run uninstall --yes again.",
        "pt": "Alguns arquivos não puderam ser apagados. Feche programas que os usem e rode uninstall --yes "
              "de novo.",
    },
    # Plain-language notes that are not errors.
    "test_ok": {
        "en": "The account answered and its inbox can be read.",
        "pt": "A conta respondeu e a caixa de entrada pode ser lida.",
    },
    "python_old": {
        "en": "This tool needs Python 3.10 or newer. Install it from python.org, or on Windows run: "
              "winget install Python.Python.3.12",
        "pt": "Esta ferramenta precisa do Python 3.10 ou mais novo. Instale pelo python.org ou, no Windows, "
              "rode: winget install Python.Python.3.12",
    },
    "plain_file": {
        "en": "No system password store was available, so the password sits in a private file of this tool.",
        "pt": "Nenhum cofre de senhas do sistema estava disponível, então a senha ficou em um arquivo privado "
              "desta ferramenta.",
    },
    "password_file_next": {
        "en": "Open the file, paste the password on the first line, save it, close the editor, then run "
              "accounts password-save {name}.",
        "pt": "Abra o arquivo, cole a senha na primeira linha, salve, feche o editor e rode "
              "accounts password-save {name}.",
    },
    "fix_auth_failed": {
        "en": "Create a new app password and run accounts password-file {name}.",
        "pt": "Crie uma nova senha de app e rode accounts password-file {name}.",
    },
    "fix_app_password_required": {
        "en": "Create an app password in the account's security settings, then run accounts password-file {name}.",
        "pt": "Crie uma senha de app nas configurações de segurança da conta e rode accounts password-file {name}.",
    },
    "fix_web_login_required": {
        "en": "Sign in to the mailbox in a browser once, then run accounts test {name} again.",
        "pt": "Entre na caixa de e-mail pelo navegador uma vez e rode accounts test {name} de novo.",
    },
    "fix_blocked_by_admin": {
        "en": "Ask your administrator to allow IMAP for this mailbox.",
        "pt": "Peça ao seu administrador para liberar o IMAP desta caixa.",
    },
    "fix_host_not_found": {
        "en": "Check the IMAP host and your connection, or add the account again with the right --imap-host.",
        "pt": "Confira o host IMAP e a sua conexão, ou adicione a conta de novo com o --imap-host certo.",
    },
    "fix_timeout": {
        "en": "Check your connection and run accounts test {name} again in a moment.",
        "pt": "Confira a sua conexão e rode accounts test {name} de novo em instantes.",
    },
    "fix_tls_failed": {
        "en": "Fix the date and time of this computer, then run accounts test {name} again.",
        "pt": "Acerte a data e a hora deste computador e rode accounts test {name} de novo.",
    },
}


def known(code) -> bool:
    return isinstance(code, str) and code in MESSAGES


def _from_locale() -> str | None:
    try:
        name = (locale.getlocale()[0] or "").lower()
    except Exception:  # a locale the C library cannot describe is no locale at all
        return None
    return "pt" if name.startswith(("pt", "portuguese")) else None


def lang(cfg=None) -> str:
    """"pt" or "en": the config's language, else MTM_LANG, else Portuguese for a Portuguese locale, else English."""
    for choice in (getattr(cfg, "language", None), os.environ.get("MTM_LANG")):
        if isinstance(choice, str) and choice.strip()[:2].lower() in LANGUAGES:
            return choice.strip()[:2].lower()
    return _from_locale() or DEFAULT_LANG


_detect = lang  # `error_message` has a parameter called `lang`, which hides the function inside it


def t(key: str, lang: str = DEFAULT_LANG, **fmt) -> str:
    """The sentence for `key` in `lang` (English when that language lacks it, a generic one for an unknown key)."""
    entry = MESSAGES.get(key)
    if entry is None:
        return _GENERIC.get(lang, _GENERIC[DEFAULT_LANG])
    text = entry.get(lang) or entry[DEFAULT_LANG]
    try:
        return text.format(**fmt) if fmt else text
    except (KeyError, IndexError, ValueError):
        return text


def error_message(code: str, lang: str | None = None) -> str:
    """One plain sentence for an error code, in `lang` (default: the language `lang()` finds)."""
    return t(code, lang or _detect(None))


class ReadError(Exception):
    """A failure of `triage` or `show` that the command reports by its `code`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
