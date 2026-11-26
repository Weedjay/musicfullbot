# Build do MusicFull Bot 3.1

O usuário recebe somente `dist/MusicFullBot_Setup_3.1.exe`. O setup visual usa CustomTkinter/Pillow e contém um engine Inno Setup; o engine instala a distribuição onedir do aplicativo. O setup continua independente do WebView2. O aplicativo 3.1 usa a interface HTML/CSS/JavaScript empacotada em PyWebView, requer .NET Framework 4.8+ e Microsoft Edge WebView2 Runtime. O computador de destino não precisa de Python, Node, Electron ou ferramentas de build.

## Gerar

No Windows 64 bits, com o ambiente local e `requirements-lock.txt` instalados:

```powershell
& .\.venv-local\Scripts\python.exe installer\build\build_setup.py --iscc .tools\InnoSetup\ISCC.exe
```

O compilador local usado nesta entrega é Inno Setup 6.7.4, obtido do projeto oficial. O script aceita `--iscc` ou encontra `.tools/InnoSetup/ISCC.exe`; não instala ferramentas nem modifica registros do Windows. Não reutilize uma venv de outro computador.

Etapas:

1. Reutiliza `MusicFullBotFast.spec` para gerar `installer/build-output/app/MusicFullBot-Rapido/`.
2. Confere Python/Tcl/Tk, imagens, bancos de prompts, Playwright/Node e FFmpeg. Rejeita perfis, cookies, históricos, músicas e ambientes de desenvolvimento no payload; registra inventário SHA-256.
3. Copia a licença do compilador para `LICENSES` no aplicativo e para os notices do setup.
4. Compila `installer/engine/musicfull.iss` em `installer/build-output/setup-engine.exe`.
5. Gera o wrapper visual onefile pelo `MusicFullBotSetup.spec`, incluindo o engine uma única vez em `engine/setup-engine.exe`.

`installer/build-output/build-report.json` e `logs/` registram etapas, ferramentas, hashes e falhas. Entregue o arquivo final apenas quando o relatório indicar `success: true` e `final_setup_built: true`; conferir um relatório de preparação de engine não equivale ao setup final.

Para gerar/auditar somente o aplicativo enquanto o engine é finalizado, use `--app-only`. Para preparar app + engine enquanto a interface é finalizada, acrescente `--skip-setup`. Para refazer somente a interface, `--skip-app --skip-engine` aceita apenas manifests que coincidam com fontes, payload, licença e engine atuais. O manifesto nativo inclui o script Inno, o template `installer/engine/install-marker.ini` em UTF-16LE com BOM, o ícone e o arquivo de idioma consumido pelo compilador; qualquer mudança invalida a reutilização. Qualquer mudança relevante exige reconstrução da etapa correspondente.

```powershell
& .\.venv-local\Scripts\python.exe installer\build\build_setup.py --audit-only installer\build-output\app\MusicFullBot-Rapido --report installer\build-output\path-audit.json
& .\.venv-local\Scripts\python.exe -m unittest discover -s installer\build\tests -v
```

## Caminhos e dados

O aplicativo encontra recursos em `sys._MEIPASS`/`__file__`, e mantém configurações, biblioteca, recibos, histórico, logs e perfil Brave em `%LOCALAPPDATA%/MusicFull Bot`. Em instalação nova, o setup sugere `MusicFull Bot` na raiz da unidade do Windows, normalmente `C:\MusicFull Bot`. Ao abrir o setup, ele apenas calcula o caminho; a verificação de escrita acontece ao clicar em Instalar. Se esse padrão não foi alterado e o usuário não tiver permissão de escrita, o setup informa o uso de `%LOCALAPPDATA%/Programs/MusicFull Bot`, sem pedir elevação. Um caminho escolhido pelo usuário ou uma instalação já registrada não muda silenciosamente; uma atualização prioriza o caminho registrado.

A pasta padrão de músicas é `Documentos/MusicFull Bot/songs`, localizada pela pasta Documentos atual do Windows, incluindo OneDrive ou redirecionamento. O setup cria essa pasta sem substituir conteúdo; ela permanece na desinstalação. Um destino já salvo no aplicativo é preservado, e o usuário pode escolher outro. Configurações e perfil ficam separados do diretório de instalação e das músicas. O payload não inclui dados pessoais.

O navegador de geração é escolhido nos cards de Preferências: Brave ou Google Chrome externo instalado. A detecção usa os diretórios absolutos conhecidos em Program Files, Program Files (x86) e LOCALAPPDATA; um navegador indisponível não é substituído silenciosamente por outro. O pacote leva o driver Node/JavaScript do Playwright, mas não exige baixar Chromium gerenciado. O FFmpeg necessário já acompanha o onedir. Os testes de paths usam CWD distinto e um LOCALAPPDATA temporário, sem construir Store no perfil real; isso não substitui a validação de instalação em uma máquina limpa.

## Próximas versões

Alinhe `musicfull/version.py`, `installer/engine/protocol.py`, `ProductVersion` do engine, este build script e os recursos PE de app/setup. Preserve AppId e mutex existentes para atualizações. O nome externo desta entrega é 3.1; a versão interna/PE é 3.1.0/3.1.0.0.

A marca atual é a mesma onda verde de cinco barras no app e no setup. O PNG é RGBA de 256 × 256 px; o ICO contém 16, 20, 24, 32, 40, 48, 64, 96, 128 e 256 px. O instalador desenha a marca e o pulso com arte local, carrega Manrope TTF somente no processo e mantém a fonte/licença em installer/assets/fonts. O recurso PE do wrapper não declara empresa ou certificado. Não há assinatura Authenticode própria configurada; o build não inventa nem aplica assinatura digital.

## Fontes para manutenção

Após congelar as fontes e concluir as verificações, gere o arquivo separado de manutenção:

```powershell
& .\.venv-local\Scripts\python.exe installer\build\package_sources.py --report installer\build-output\source-report.json
```

O resultado é `dist/MusicFullBot_3.1_Fontes_Instalador.zip`, com código, testes, imagens usadas, configurações de build e documentação. O script usa uma seleção explícita, exclui ambientes, caches, builds, outros releases e dados pessoais, verifica alterações durante a leitura e inclui um manifesto SHA-256. O único INI selecionado é o template do engine, preservado byte por byte; INIs de dados pessoais não entram. O ZIP não contém o aplicativo compilado, o compilador Inno nem o engine compilado; o README explica como reconstruí-los.

## QA isolada

Compile um engine separado com `/DQA_MODE` e nome próprio para executar `tools/check_installer.py --engine <engine-QA.exe> --browser`. Nunca use o engine de produção nesse comando. A opção `--browser` valida o Brave temporário em `about:blank` pelo Playwright empacotado, sem sessão de produção ou consumo de créditos. O aplicativo também aceita `--self-test-browser-report <arquivo.json>` para essa verificação isolada.

Com uma instalação QA ainda existente (antes da desinstalação), `check_shortcuts.py` lê os dois atalhos redirecionados usando COM. Sem `--execute`, faz somente inspeção; com essa opção, cria cópias dentro de QAroot com `--self-test-report`, abre cada `.lnk` literalmente pelo ShellExecuteEx e aguarda o aplicativo fechar sozinho. Os links originais são conferidos por SHA-256 e não recebem `Save`. Target, ícone e WorkingDirectory devem apontar para o aplicativo QA. LOCALAPPDATA, APPDATA e TEMP do teste ficam isolados e Python é retirado do PATH do aplicativo. USERPROFILE é preservado para o Shell resolver corretamente os blocos KnownFolder dos links; o self-test redireciona DATA antes de construir o aplicativo e não lê a biblioteca ou perfil reais.

```powershell
& .\.venv-local\Scripts\python.exe installer\build\check_shortcuts.py --qa-root .test-data\installer-3.1\<sessao>
& .\.venv-local\Scripts\python.exe installer\build\check_shortcuts.py --qa-root .test-data\installer-3.1\<sessao> --execute --report .test-data\installer-3.1\<sessao>\shortcut-report.json
```

O script rejeita instalações sem o AppId específico de QA e caminhos fora de `.test-data`. O teste verifica a pasta de trabalho declarada no atalho; o lançador usa outra pasta, e o teste direto do EXE em `check_installer.py` cobre CWD arbitrário. No engine QA, Documentos também é redirecionado para `QAroot/personal/Documents`, e o self-test do aplicativo usa uma pasta Documentos temporária. Se o autoclose exceder o prazo, o relatório mantém o PID e indica falha; não afirma que o processo terminou. Consulte o [checklist de evidências](QA_CHECKLIST.md) para diferenciar testes executados de etapas pendentes.

## Terceiros

O engine utiliza Inno Setup, de Jordan Russell e colaboradores, sem representar esses autores como publisher do MusicFull Bot. A licença oficial é preservada em `LICENSES/InnoSetup-LICENSE.txt` no aplicativo instalado e em `licenses` no setup. Consulte [licença do Inno Setup](https://jrsoftware.org/files/is/license.txt) e [site oficial](https://jrsoftware.org/).

Python, Tcl/Tk, CustomTkinter, Pillow, PyWebView, Python.NET, Playwright/Node, imageio-ffmpeg/FFmpeg e as demais dependências mantêm suas próprias licenças. Manrope inclui a licença OFL; Lucide inclui LICENSE local, também preservado no ZIP de fontes. Os avisos que acompanham os pacotes são preservados pelo empacotamento; não remova os arquivos de licença das dependências na distribuição.

## Interface desktop web 3.1

A pasta canônica é `musicfull/web_assets/`; no onedir fica em `_internal/musicfull/web_assets/`. HTML, CSS, JavaScript, imagens, fontes locais e suas licenças entram no aplicativo e no ZIP de fontes. A mesma interface pode ser servida pela prévia, com adaptador de dados isolado; a bridge nativa mantém geração, armazenamento e ações no Python. O build inclui e audita `webview/js`, as assemblies Core/WinForms, o WebView2Loader x64, Python.Runtime e ClrLoader. O fingerprint compara todos os arquivos web para impedir reutilizar um frontend antigo por `--skip-app`.

O renderer deve ser forçado para `edgechromium`. Não há fallback silencioso para MSHTML, nem Chromium/CEF/Qt empacotado. O detector `musicfull.webview_runtime.webview_runtime_status()` consulta somente o registro e retorna `available`, `message` e `download_url`; ausências precisam aparecer como erro útil no aplicativo/instalador. Ele não instala componentes nem cria perfis. O runtime Evergreen compartilhado e atualizado pelo Windows evita acrescentar um navegador completo ao payload. Se faltar, encaminhe ao instalador oficial da Microsoft por uma escolha explícita da pessoa; não execute instalação silenciosa como efeito de abrir o aplicativo.

O perfil da interface deve ficar separado do `browser-profile` do Brave de geração, por exemplo em `%LOCALAPPDATA%/MusicFull Bot/webview-profile`; esse diretório fica fora do payload e das fontes. O backend Playwright e os navegadores de geração continuam separados da janela web. O perfil legado Brave permanece em DATA/browser-profile; Chrome usa DATA/browser-profiles/chrome. Todos pertencem ao aplicativo; perfis pessoais existentes desses navegadores não são reutilizados. A UI legacy CTk e o instalador CTk permanecem disponíveis para rollback.

Pacotes fixados: pywebview 6.2.1, pythonnet 3.2.1, clr_loader 0.3.1, cffi 2.1.1, pycparser 3.12, bottle 0.13.4 e proxy_tools 0.1.0. Use `requirements-lock.txt` para reproduzir o ambiente. A extensão do build não equivale a uma validação da nova interface; execute smoke tests fonte/frozen, prévia e QA de atualização antes de publicar.

Os artefatos 3.0 continuam em `dist` e têm cópias verificadas em `release-backups/3.0.0` com manifesto SHA-256. O build 3.1 escreve nomes diferentes de setup e ZIP. Os IDs de instalação e mutex permanecem estáveis para uma atualização gerenciada.

Fontes primárias: [PyWebView/instalação](https://pywebview.flowrl.com/guide/installation.html), [PyWebView/empacotamento](https://pywebview.flowrl.com/guide/freezing.html), [runtime Python.NET](https://pythonnet.github.io/pythonnet/python.html#loading-a-runtime), [distribuição WebView2](https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution).

No QA dos atalhos, o ambiente descartável de execução fica em uma pasta curta `mf-lnk-*` no TEMP normal e é limpo ao final. Os links originais, clones e relatórios permanecem sob QAroot. Isso evita que caminhos artificiais QAroot/UUID/shortcut-diagnostics/UUID/temp ultrapassem MAX_PATH nos subdiretórios do Chromium. O aplicativo instalado foi aprovado diretamente sem alteração de código para essa falha do harness.
