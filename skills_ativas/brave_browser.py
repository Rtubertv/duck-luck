
import json
import socket
import threading
import uuid
from pathlib import Path
from queue import Queue, Empty
from urllib.parse import urlparse


SOCKET_PATH = Path.home() / ".cache/jarvis/brave.sock"

pagina_atual = {
    "url": "",
    "title": "",
    "text": ""
}

lock = threading.Lock()
comandos = Queue()
pendentes = {}

_servidor = None
_thread_servidor = None


def responder(conexao, dados):
    corpo = json.dumps(
        dados,
        ensure_ascii=False
    ).encode("utf-8") + b"\n"

    conexao.sendall(corpo)


def processar_mensagem(dados):
    tipo = dados.get("type")

    if tipo == "poll":
        try:
            comando = comandos.get_nowait()
            return {"command": comando}
        except Empty:
            return {"command": None}

    if tipo == "result":
        request_id = dados.get("request_id")

        with lock:
            item = pendentes.get(request_id)

            if item:
                item["result"] = dados
                item["event"].set()

        return {"ok": bool(item)}

    if tipo == "page":
        pagina = dados.get("data", {})

        url = str(pagina.get("url", ""))[:4096]
        esquema = urlparse(url).scheme.lower()

        if esquema not in ("http", "https"):
            return {"error": "URL inválida."}

        with lock:
            pagina_atual["url"] = url
            pagina_atual["title"] = str(
                pagina.get("title", "")
            )[:1000]
            pagina_atual["text"] = str(
                pagina.get("text", "")
            )[:2_000_000]

        return {"ok": True}

    return {"error": "Mensagem desconhecida."}


def atender_cliente(conexao):
    try:
        arquivo = conexao.makefile("rb")
        linha = arquivo.readline(5_000_001)

        if not linha:
            return

        dados = json.loads(linha.decode("utf-8"))
        resultado = processar_mensagem(dados)
        responder(conexao, resultado)

    except Exception as erro:
        try:
            responder(conexao, {"error": str(erro)})
        except Exception:
            pass

    finally:
        conexao.close()


def servidor_socket():
    global _servidor

    SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)

    try:
        SOCKET_PATH.unlink(missing_ok=True)

        servidor = socket.socket(
            socket.AF_UNIX,
            socket.SOCK_STREAM
        )

        servidor.bind(str(SOCKET_PATH))
        SOCKET_PATH.chmod(0o600)
        servidor.listen(10)

        _servidor = servidor

        while True:
            conexao, _ = servidor.accept()

            threading.Thread(
                target=atender_cliente,
                args=(conexao,),
                daemon=True
            ).start()

    except Exception as erro:
        print("[JARVIS BRAVE] Erro no socket:", erro)


def iniciar():
    global _thread_servidor

    if _thread_servidor and _thread_servidor.is_alive():
        return "JARVIS Native Bridge já está iniciado."

    _thread_servidor = threading.Thread(
        target=servidor_socket,
        name="JARVIS-Native-Bridge",
        daemon=True
    )

    _thread_servidor.start()

    return "JARVIS Native Bridge iniciado."


def ler_pagina():
    with lock:
        dados = dict(pagina_atual)

    if not dados["url"]:
        return "Nenhuma página do Brave foi recebida ainda."

    return (
        f"Título: {dados['title'] or '(sem título)'}\n"
        f"URL: {dados['url']}\n\n"
        f"Conteúdo da página:\n"
        f"{dados['text'] or '(sem texto disponível)'}"
    )


def abrir_url(url):
    if not isinstance(url, str):
        return "Erro: a URL precisa ser um texto."

    url = url.strip()

    if not url or len(url) > 4096:
        return "Erro: URL vazia ou muito longa."

    partes = urlparse(url)

    if partes.scheme.lower() not in ("http", "https"):
        return "Erro: use uma URL HTTP ou HTTPS."

    if not partes.netloc:
        return "Erro: endereço inválido."

    request_id = str(uuid.uuid4())
    evento = threading.Event()

    with lock:
        pendentes[request_id] = {
            "event": evento,
            "result": None
        }

    comandos.put({
        "action": "open_url",
        "url": url,
        "request_id": request_id
    })

    try:
        if not evento.wait(timeout=30):
            return (
                "Erro: o Brave não confirmou a abertura "
                "da página em 30 segundos."
            )

        with lock:
            resultado = pendentes[request_id]["result"]

        if resultado.get("ok"):
            return (
                "O Brave confirmou a abertura da página. "
                f"URL: {url}"
            )

        return (
            "O Brave não conseguiu abrir a página: "
            + str(resultado.get("error", "erro desconhecido"))
        )

    finally:
        with lock:
            pendentes.pop(request_id, None)


def executar(nome, argumentos=None):
    argumentos = argumentos or {}

    if nome == "read_current_brave_page":
        return ler_pagina()

    if nome == "brave_open_url":
        return abrir_url(argumentos.get("url", ""))

    return f"Ferramenta Brave desconhecida: {nome}"


TOOL_DEFINITION = {
    "type": "function",
    "function": {
        "name": "read_current_brave_page",
        "description": (
            "Lê o título, a URL e o conteúdo textual da aba atual do Brave, usando a extensão conectada. Use quando o usuário pedir para resumir, explicar, analisar ou consultar a página que já está aberta. Não abre sites nem navega para outras URLs. Se não houver uma página disponível, informe isso."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        }
    }
}


OPEN_URL_TOOL_DEFINITION = {
    "type": "function",
    "function": {
        "name": "brave_open_url",
        "description": (
            "Envia uma URL HTTP ou HTTPS completa para ser aberta em uma nova aba do Brave pela extensão. Use quando o usuário pedir para abrir um site ou link. Não use para pesquisar informações nem para ler a página atual. O resultado confirma o envio à extensão, não necessariamente que a página terminou de abrir."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "URL completa do site."
                }
            },
            "required": ["url"]
        }
    }
}

