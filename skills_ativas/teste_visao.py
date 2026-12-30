
import base64
import json
import urllib.request
import mss

print("Capturando a tela...")

with mss.mss() as captura:
    monitor = captura.monitors[1]
    imagem = captura.grab(monitor)
    png = mss.tools.to_png(imagem.rgb, imagem.size)
    imagem_base64 = base64.b64encode(png).decode("utf-8")

print("Enviando imagem para o Gemma 4...")

dados = {
    "model": "gemma4:e4b",
    "stream": False,
    "think": False,
    "messages": [
        {
            "role": "user",
            "content": "Descreva o que aparece nesta captura de tela.",
            "images": [imagem_base64]
        }
    ]
}

requisicao = urllib.request.Request(
    "http://localhost:11434/api/chat",
    data=json.dumps(dados).encode("utf-8"),
    headers={"Content-Type": "application/json"}
)

try:
    with urllib.request.urlopen(requisicao, timeout=120) as resposta:
        resultado = json.loads(resposta.read().decode("utf-8"))

    print("\n===== VISÃO DO JARVIS =====\n")
    print(resultado["message"]["content"])

except Exception as erro:
    print("ERRO:", erro)
