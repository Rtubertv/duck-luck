function enviarPagina() {
    const dados = {
        url: location.href,
        title: document.title,
        text: document.body ? document.body.innerText : ""
    };

    chrome.runtime.sendMessage({
        type: "NEXUS_PAGE",
        data: dados
    }, resposta => {
        if (chrome.runtime.lastError) {
            console.error(
                "[NEXUS] Erro:",
                chrome.runtime.lastError.message
            );
        }
    });
}

enviarPagina();
