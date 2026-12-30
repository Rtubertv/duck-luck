import configparser
import difflib
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

APPLICATION_DIRS = [
    Path.home() / ".local/share/applications",
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
]

TOOL_DEFINITION = {
    "type": "function",
    "function": {
        "name": "open_application",
        "description": (
            "Abre programas instalados no Linux Mint. Use quando o usuário pedir para iniciar um aplicativo local, como Brave, Firefox, Steam, Discord, terminal, gerenciador de arquivos, configurações ou editor de código. Informe o nome do programa no argumento application. Para abrir um site em uma nova aba do Brave, use brave_open_url. Não use esta ferramenta para pesquisar na internet."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "application": {
                    "type": "string",
                    "description": "Nome do aplicativo."
                }
            },
            "required": ["application"]
        }
    }
}


def normalizar(texto):
    texto = texto.casefold().strip()
    texto = re.sub(r"\.desktop$", "", texto)
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    return " ".join(texto.split())


def listar_aplicativos():
    apps = []
    vistos = set()

    for pasta in APPLICATION_DIRS:
        if not pasta.is_dir():
            continue

        for arquivo in pasta.rglob("*.desktop"):
            try:
                config = configparser.ConfigParser(
                    interpolation=None,
                    strict=False
                )
                config.optionxform = str
                config.read(arquivo, encoding="utf-8")

                secao = config["Desktop Entry"]

                if secao.get("Type", "Application") != "Application":
                    continue
                if secao.get("Hidden", "false").lower() == "true":
                    continue
                if secao.get("NoDisplay", "false").lower() == "true":
                    continue

                nome = secao.get("Name", "").strip()
                comando = secao.get("Exec", "").strip()

                if not nome or not comando:
                    continue

                identificador = arquivo.relative_to(pasta).as_posix()
                identificador = identificador.replace("/", "-")
                identificador = identificador.removesuffix(".desktop")

                if identificador in vistos:
                    continue

                vistos.add(identificador)

                nomes = [nome, arquivo.stem]
                nomes += [
                    valor for chave, valor in secao.items()
                    if chave.startswith("Name[")
                ]

                apps.append({
                    "name": nome,
                    "names": nomes,
                    "id": identificador,
                    "exec": comando
                })

            except Exception:
                continue

    return apps


def encontrar_aplicativo(nome, apps):
    alvo = normalizar(nome)
    melhor = None
    maior = 0

    for app in apps:
        for nome_app in app["names"]:
            candidato = normalizar(nome_app)

            if alvo == candidato:
                return app

            pontuacao = difflib.SequenceMatcher(
                None, alvo, candidato
            ).ratio()

            if alvo in candidato or candidato in alvo:
                pontuacao = max(pontuacao, 0.88)

            if pontuacao > maior:
                maior = pontuacao
                melhor = app

    return melhor if maior >= 0.68 else None


def executar(arguments):
    if isinstance(arguments, dict):
        nome = arguments.get("application") or arguments.get("name") or ""
    elif isinstance(arguments, str):
        nome = arguments
    else:
        nome = ""

    if not isinstance(nome, str) or not nome.strip():
        return "Não recebi o nome do aplicativo."

    apps = listar_aplicativos()
    app = encontrar_aplicativo(nome, apps)

    if app is None:
        return f"Não encontrei '{nome}' entre os aplicativos instalados."

    try:
        gtk_launch = shutil.which("gtk-launch")

        if gtk_launch:
            subprocess.Popen(
                [gtk_launch, app["id"]],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=os.environ.copy()
            )
        else:
            comando = re.sub(r"%[fFuUdDnNickvm]", "", app["exec"])
            partes = shlex.split(comando)

            if not partes:
                return f"O comando de {app['name']} está vazio."

            subprocess.Popen(
                partes,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=os.environ.copy()
            )

        return f"Solicitei ao Linux a abertura de {app['name']}."

    except Exception as erro:
        return f"Não consegui abrir {app['name']}: {erro}"
