const HOST_NAME = "com.nexus.brave";

let nativePort = null;
let pollTimer = null;
let reconnectTimer = null;

function conectar() {
    if (nativePort) return;

    try {
        nativePort = chrome.runtime.connectNative(HOST_NAME);

        nativePort.onMessage.addListener(async (message) => {
            if (message.error) {
                console.error("[NEXUS] Native Host:", message.error);
                return;
            }

            if (message.command?.action === "open_url") {
                const comando = message.command;

                try {
                    const aba = await chrome.tabs.create({
                        url: comando.url,
                        active: true
                    });

                    nativePort?.postMessage({
                        type: "result",
                        request_id: comando.request_id,
                        ok: true,
                        tabId: aba.id,
                        url: aba.url || comando.url
                    });

                } catch (erro) {
                    nativePort?.postMessage({
                        type: "result",
                        request_id: comando.request_id,
                        ok: false,
                        error: erro.message
                    });
                }
            }
        });

        nativePort.onDisconnect.addListener(() => {
            console.error(
                "[NEXUS] Desconectado:",
                chrome.runtime.lastError?.message
            );

            nativePort = null;

            if (pollTimer) clearInterval(pollTimer);
            pollTimer = null;

            clearTimeout(reconnectTimer);
            reconnectTimer = setTimeout(conectar, 3000);
        });

        pollTimer = setInterval(() => {
            if (!nativePort) return;

            try {
                nativePort.postMessage({type: "poll"});
            } catch (erro) {
                console.error("[NEXUS] Poll:", erro);
            }
        }, 600);

        console.log("[NEXUS] Browser Bridge conectado.");

    } catch (erro) {
        console.error("[NEXUS] Falha na conexão:", erro);
        nativePort = null;
        reconnectTimer = setTimeout(conectar, 3000);
    }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.type === "NEXUS_PAGE") {
        if (!nativePort) {
            sendResponse({error: "Native Host desconectado."});
            return;
        }

        try {
            nativePort.postMessage({
                type: "page",
                data: message.data
            });

            sendResponse({ok: true});
        } catch (erro) {
            sendResponse({error: erro.message});
        }
    }
});

conectar();
