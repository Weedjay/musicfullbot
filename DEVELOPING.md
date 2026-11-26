# Desenvolvimento do MusicFull Bot

Fontes da versão **3.2.3**, build **2026.11.26-editor-layout.1**. Desenvolvedor: **Sebastian Freitas**.

## Preparar o ambiente

O ambiente local utilizado na entrega é Windows x64 com Python **3.12.14**. Crie um ambiente virtual novo no computador de desenvolvimento; não copie uma venv de outra máquina.

```powershell
py -3.12 -m venv .venv-local
.\.venv-local\Scripts\python.exe -m pip install -r requirements-lock.txt
```

As dependências estão fixadas em `requirements-lock.txt`; `requirements.txt` descreve as dependências principais. O aplicativo usa PyWebView 6.2.1, Python.NET 3.2.1, Playwright 1.64.0 e PyInstaller 6.22.3 no ambiente fixado.

Requisitos de execução da janela:

- [Microsoft Edge WebView2 Runtime Evergreen](https://developer.microsoft.com/microsoft-edge/webview2/#download-section).
- [.NET Framework 4.8 ou posterior](https://dotnet.microsoft.com/download/dotnet-framework/net48).
- Internet e uma conta própria do Musicful para operações reais.
- Brave ou Google Chrome para os modos externos e os testes que usam navegador Chromium instalado.

Não é preciso executar `playwright install` para os fluxos que usam WebView2 ou um navegador externo detectado. O projeto não inclui o compilador Inno Setup nem ambientes Python prontos.

## Abrir o aplicativo

Na raiz do repositório:

```powershell
.\.venv-local\Scripts\python.exe main.py
```

`ABRIR_MUSICFULL.bat` executa o mesmo ponto de entrada e prefere `.venv-local`, com fallback para `.venv`. A janela de produção inicia em tela cheia. O aplicativo mantém dados por usuário em `%LOCALAPPDATA%\MusicFull Bot`; a pasta inicial de músicas é a pasta Documentos do Windows seguida de `MusicFull Bot\songs`.

A conta e o perfil do Musicful são locais ao computador. Não copie cookies, perfis, senhas, arquivos de sessão ou relatórios reais para o repositório. O campo de credenciais do fluxo integrado não é um arquivo de configuração para preencher no código.

## Arquitetura

| Componente | Responsabilidade |
| --- | --- |
| `main.py` | Entrada e opções de diagnóstico/self-test |
| `musicfull/desktop.py` | `NativeHost`, ciclo de vida da janela, fullscreen e serviços |
| `musicfull/desktop_bridge.py` | Contrato entre interface local e serviços Python |
| `musicfull/web_assets/` | Interface final e prévia: HTML/CSS/JavaScript e recursos locais |
| `musicfull/embedded.py` | WebView2 filho que hospeda o Musicful, perfil separado e viewport |
| `musicfull/internal_browser.py` | Integração Playwright/CDP com o alvo exato da aba integrada |
| `musicfull/musicful.py` | Preparação do formulário, geração e acompanhamento do lote |
| `musicfull/site_notices.py` | Tratamento do aviso promocional específico |
| `musicfull/tasks.py` | Worker e comandos de execução fora da thread visual |
| `musicfull/storage.py`, `musicfull/paths.py` | Dados persistentes, migrações e caminhos |
| `musicfull/downloads.py` | Validação do áudio e gravação numerada |
| `musicfull/diagnostics.py` | Logs, exportação e ocultação de dados sensíveis reconhecidos |
| `musicfull/ui.py` | Interface CTk legada, mantida para compatibilidade e testes |
| `installer/ui.py`, `installer/setup.py` | Interface visual e entrada do instalador |
| `installer/engine/` | Instalação, atualização, atalhos e desinstalação pelo Inno Setup |

O conteúdo remoto do Musicful fica separado da interface local e da bridge do aplicativo. A camada de tarefas e o armazenamento continuam em Python. A prévia utiliza os mesmos arquivos visuais da versão desktop.

Ao alterar a automação, preserve a associação dos IDs do lote, os recibos, a retomada e o único envio de geração. Na preparação Simple, Instrumental já ligado é apenas conferido; não deve ser desligado e ligado novamente a cada prompt. Um resultado incerto de Create não autoriza repetir automaticamente a solicitação.

## Prévia da interface com dados isolados

Em um terminal na raiz:

```powershell
.\.venv-local\Scripts\python.exe tools\preview_studio.py --port 8765 --data-dir .test-data\preview-dev --ready-file .test-data\preview-dev-ready.json
```

Em outro terminal, abra a URL completa gerada pelo servidor:

```powershell
$preview = Get-Content .test-data\preview-dev-ready.json | ConvertFrom-Json
Start-Process $preview.url
```

Esse modo usa a interface final com armazenamento isolado e geração desabilitada. A URL contém o acesso local da prévia; não publique seu conteúdo. Encerre o servidor com Ctrl+C. A aba remota integrada, o download nativo e o comportamento da janela precisam ser validados no aplicativo real; uma prévia no navegador não substitui esses testes.

## Testes sem geração paga

Os comandos abaixo são pontos de entrada existentes. Execute conforme a alteração e inspecione o resultado; a existência do comando não significa que todo o conjunto já passou no seu computador.

```powershell
.\.venv-local\Scripts\python.exe -m unittest discover -s tests -v
.\.venv-local\Scripts\python.exe -m unittest discover -s installer\build\tests -v
.\.venv-local\Scripts\python.exe -m compileall -q main.py musicfull installer tools tests
```

Testes como `test_editor_layout.py` usam páginas locais/interceptadas e bloqueiam tráfego externo; `test_musicful_workspace.py` verifica a interface real com host simulado. Os testes de navegador dependem de Brave/Chrome instalado; confira skips e pré-requisitos no próprio teste.

Smoke test da janela nativa com dados temporários:

```powershell
.\.venv-local\Scripts\python.exe main.py --self-test-report .test-data\source-webview-smoke.json
```

Esse comando abre e fecha uma janela real e não gera músicas. Testes `check_*.py`, `probe_*.py` e ferramentas `tools/check_*.py` têm propósitos e pré-requisitos próprios: leia o arquivo antes de executar. `tools/check_live_simple.py --generate` é um teste real separado que exige conta e pode consumir créditos; não faz parte dos comandos de teste local acima.

## Gerar o instalador

Obtenha o [Inno Setup no site oficial](https://jrsoftware.org/isinfo.php), com seus arquivos de idioma e licença. O build existente utilizou Inno Setup 6.7.4. Coloque a instalação completa do compilador em `.tools\InnoSetup` ou informe o caminho para `ISCC.exe` com `--iscc`. Copiar apenas o executável do compilador pode deixar recursos exigidos ausentes.

```powershell
.\.venv-local\Scripts\python.exe installer\build\build_setup.py --iscc .tools\InnoSetup\ISCC.exe
```

Fluxo implementado:

1. Empacota o aplicativo onedir com `MusicFullBotFast.spec`, reutilizando `MusicFullBot.spec`.
2. Audita os recursos, dependências e arquivos privados proibidos no payload.
3. Compila o engine `installer/engine/musicfull.iss`.
4. Empacota o instalador visual com `installer/build/MusicFullBotSetup.spec`.

Saída atual: **`dist\MusicFullBot_Setup_3.2.3.exe`**. O relatório fica em `installer\build-output\build-report.json`; confira `success: true` e `final_setup_built: true`. O build não instala o programa no computador e não equivale à validação do instalador em uma máquina limpa.

O script também aceita `--app-only`, `--skip-setup`, `--skip-app`, `--skip-engine`, `--audit-only` e `--report`; veja `--help`. As opções de reutilização exigem manifests e hashes compatíveis com as fontes atuais. O executável onedir depende de toda a sua pasta `_internal`; para distribuir aos usuários, prefira o Setup final.

Para a próxima versão, alinhe `musicfull/version.py`, `installer/engine/protocol.py`, `installer/engine/musicfull.iss`, `installer/build/build_setup.py`, os recursos `app-version-info.txt`/`setup-version-info.txt` e `installer/build/MusicFullBotSetup.spec`. Preserve os IDs e mutex de instalação usados nas atualizações.

## Escopo do repositório e documentação histórica

Código, recursos, fontes/ícones com avisos, catálogos, testes, scripts e configurações de build fazem parte das fontes. `.venv*`, `.tools`, caches, `build`, `dist`, `installer/build-output`, dados de teste gerados, logs, perfis, músicas e compilações antigas são artefatos locais e não são necessários para editar o projeto. O instalador publicado fica em [Releases](https://github.com/Weedjay/musicfullbot/releases).

Documentos anteriores, como `LEIA-ME.md`, `VALIDACAO.md` e `installer/build/README.md`, contêm histórico e referências às versões 3.0/3.1. Para abrir e reconstruir a versão atual, priorize este documento, `README.md`, os scripts e os metadados 3.2.3. Evidências antigas não comprovam testes novos.

Preserve as licenças de terceiros, incluindo as das fontes Manrope, ícones Lucide e dependências empacotadas. Esta publicação não acrescenta uma licença nova ao código do MusicFull Bot.
