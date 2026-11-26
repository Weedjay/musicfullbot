# MusicFull Bot — 3.1

Aplicativo desktop para Windows, desenvolvido por Sebastian Freitas, que gera músicas instrumentais e baixa MP3 pelo Musicful usando Brave ou Google Chrome, conforme a escolha em Preferências. Não exige cadastro próprio: o login no Musicful é feito manualmente no navegador aberto pelo aplicativo.

A versão 3.1 traz a interface desktop HTML/CSS/JavaScript em PyWebView/WebView2, compartilhada com a prévia, preservando o backend, o catálogo e os dados locais. O setup visual continua em CustomTkinter/Inno Setup e gera `MusicFullBot_Setup_3.1.exe`. A instalação nova sugere `C:\MusicFull Bot`; sem permissão para esse padrão intocado, informa e utiliza a pasta de programas do usuário. Ela cria `Documentos\MusicFull Bot\songs` sem substituir um destino de músicas já salvo. Os artefatos 3.0 permanecem preservados, com cópias verificadas em `release-backups/3.0.0`.

A entrega 3.1 foi aprovada nos testes do aplicativo compilado, setup e instalação QA. Resultados, hashes e limites estão em `installer/VALIDACAO.txt`, `dist/VALIDACAO_3.1.txt` e no bloco atual de `VALIDACAO.md`; o histórico anterior permanece identificado abaixo. Não houve geração paga no Musicful nesta rodada.

A intro de abertura mostra o logo verde enquanto a biblioteca, fonte e conexão local são preparadas, então libera a interface principal. Em falha, oferece tentar novamente; os controles de fechar continuam disponíveis.

## Abrir e criar músicas

1. Use Windows x64 com **Microsoft Edge WebView2 Runtime Evergreen** e **.NET Framework 4.8 ou posterior**, além de Brave ou Google Chrome instalado para a geração. Internet e sua própria conta com acesso/créditos no Musicful continuam necessárias.
2. Abra `MusicFullBot_Setup_3.1.exe`, escolha o destino e instale. Depois use o atalho **MusicFull Bot**. O instalador mantém os arquivos internos necessários na pasta instalada.
3. Em **Preferências**, escolha um dos cards **Brave** ou **Google Chrome** que estiver disponível. Clique em **Conectar Musicful** e faça login manualmente no navegador escolhido. O aplicativo detecta o executável; não é necessário selecionar seu caminho. Não há troca automática para outro navegador quando o escolhido estiver indisponível.
4. Escolha categoria, variação e prompt e uma quantidade inteira positiva. Em uma configuração nova, o destino inicial é `Documentos\MusicFull Bot\songs`: crie suas subpastas de estilos ali e selecione a desejada em **Escolher pasta**. Destinos salvos são preservados.
5. Clique em **Iniciar**. A automação prepara **AI Music → Simple**, envia o texto em **Song Description** e confirma **Instrumental** pelo estado real do controle.
6. Acompanhe progresso, tempo, estimativa e atividade. **Parar** encerra o plano atual, preservando arquivos e recibos.

O EXE inclui Python, dependências e FFmpeg. Não é necessário instalar Python, Node ou o Chromium gerenciado do Playwright. O WebView2 Runtime desenha a janela desktop; o navegador escolhido nos cards é um processo separado para acessar o Musicful.

O navegador é preparado ao clicar em Conectar. As páginas e os controles são reutilizados durante a navegação. A distribuição instalada usa a versão em pasta; mantenha seus arquivos internos no local instalado.

## Requisitos da janela desktop

O WebView2 Runtime e o .NET Framework são componentes do Windows e precisam estar disponíveis antes de abrir a interface 3.1. O aplicativo confere os requisitos por leitura do registro, sem iniciar navegador, instalar programas ou alterar configurações de segurança. Se faltar um componente, mostra uma mensagem com o link oficial; a instalação é uma escolha explícita da pessoa.

- [Microsoft Edge WebView2 Runtime Evergreen](https://developer.microsoft.com/microsoft-edge/webview2/#download-section).
- [.NET Framework 4.8](https://dotnet.microsoft.com/download/dotnet-framework/net48).

O perfil visual da janela fica separado dos navegadores de geração. O Brave conserva o perfil próprio do aplicativo em `browser-profile`; Chrome usa `browser-profiles/chrome`, dentro da pasta de dados. Os perfis pessoais já existentes dos navegadores não são reutilizados. A troca de navegador exige reconectar no escolhido.

## Catálogo e interface

Uma instalação nova contém **2.100 prompts de fábrica: 21 categorias com 100 opções cada**. Todos os textos desse catálogo têm no máximo **170 caracteres e 170 unidades UTF-16**. Há 21 artes distintas de categoria, cards compactos e busca nos seletores de variação, prompt e Biblioteca.

As categorias incluem Lo-Fi, Natal, Ano Novo, Halloween, Synthwave / Terror anos 80, Trap, Phonk, Drill / UK / New York, Basquete / NBA, NFL / Super Bowl, Futebol, Trap Faroeste, Soul / R&B / Jazz, Miami / GTA VI, Relaxamento, Frequências / Ambient, Yoga, Meditação, Jesus / Adoração, GYM / Motivação e Funny / Comedy.

Os nomes exibidos identificam os presets. O MusicFull não cria títulos para publicação na SoundOn; seu outro robô DropBot continua responsável por isso. IDs e categorias são metadados; somente o texto musical é enviado ao site. As referências de frequência, como 174, 244, 823 e 963 Hz, são sugestões criativas: o aplicativo não mede nem garante uma frequência de áudio exata e não faz promessa médica ou terapêutica.

Digite para buscar, use ↑/↓ para navegar, Enter para escolher e Esc para cancelar. O sorteio respeita a categoria e a variação selecionadas. O texto pode ser abreviado visualmente no seletor; a escolha mantém seu conteúdo completo.

Editar o prompt na criação altera apenas a cópia da execução e desmarca o sorteio por geração. Para salvar permanentemente, use **Biblioteca**. Prompts pessoais/editados não são compactados automaticamente; o limite aceito pelo Musicful é verificado antes da geração, sem truncar o texto.

A janela permite redimensionamento. Categorias e métricas se reorganizam; com pouca altura ou fontes ampliadas, a sessão acompanha a rolagem para manter as ações principais acessíveis. O antigo banner do fone permanece removido.

Os dois pacotes novos preservam os 200 textos fornecidos, sem cortes: têm de 126 a 152 caracteres, cinco subestilos por categoria e 20 prompts por subestilo. Referências a loops de 15 segundos são direções criativas; não garantem a duração final.

A inclusão é aplicada uma única vez. A retirada de Dia dos Namorados possui uma migração independente e conserva uma cópia da biblioteca anterior em `library.before-musicfull-retire-valentine-v1.json`. Essa retirada não apaga músicas baixadas nem registros do histórico.

Em uma configuração sem tema salvo, a interface inicia no tema claro, em branco e verde, com pulso visual no logo. O tema escuro continua disponível em Preferências. Uma escolha de tema já salva é preservada.

## Atualização e dados locais

Os dados normalmente ficam em `%LOCALAPPDATA%\MusicFull Bot`. Feche versões antigas antes de atualizar. Não apague a pasta de dados para instalar uma nova versão.

A migração para o catálogo Studio mantém prompts pessoais, edições, escolhas de favoritos e exclusões reconhecidas. Os presets de fábrica podem ser substituídos/compactados para o novo catálogo. Uma biblioteca migrada pode ter mais de 2.100 registros por conter escolhas pessoais adicionais.

Antes de alterar uma biblioteca existente, o aplicativo preserva os bytes originais em `library.before-musicfull-studio-v2.json`, sem substituir essa primeira cópia. `library_packs.json` registra a atualização aplicada; um recibo temporário de migração permite concluir uma gravação interrompida sem refazer a seleção. Os arquivos históricos `presets.json` e `prompt_pack_2800.json` continuam incluídos para reconhecer versões anteriores.

Dados corrompidos, cópias inválidas ou edições concorrentes não são substituídos silenciosamente. Se outra instância alterar a mesma biblioteca, reabra a versão atual antes de salvar. Em falha de salvamento ao fechar, a interface pode indicar um JSON de recuperação com a edição ainda não salva. Preserve esse arquivo e os dados originais antes de reparar qualquer estado.

Histórico, recibos, plano e lote pendente são mantidos. Remover um registro do histórico não apaga o MP3; exclusão física exige confirmação. A ação de limpar todo o histórico pede confirmação e só fica disponível sem uma execução ativa. Ela remove apenas os registros do histórico: os arquivos de áudio, recibos de download e dados dos outros recursos são preservados. Não copie perfil, cookies, credenciais ou ambientes Python de outro computador. No computador de destino, faça seu próprio login manual.

## Geração, download e retomada

A quantidade aceita qualquer inteiro positivo; créditos e disponibilidade do Musicful continuam sendo limites reais. Uma geração normalmente produz duas faixas. Em metas ímpares, somente o necessário é baixado; excedentes permanecem na conta.

O aplicativo espera os cartões do lote com duração válida e download disponível, seleciona o item visível **MP3**, captura o arquivo pelo Playwright e o decodifica integralmente pelo FFmpeg antes de contabilizar. Não abre **Salvar como** a cada faixa. A numeração continua após o maior número existente, sem sobrescrever arquivos.

O lote é registrado antes do único clique em **Create Song**. Resultado incerto não provoca outro clique automático. Após uma falha sem usar Parar, a mesma pasta e quantidade podem retomar o lote e o plano original; outra pasta ou quantidade inicia uma nova tarefa. Parar arquiva o vínculo pendente e permite outra execução.

Desde a 1.3.3, os estilos resumidos do cartão Simple são informativos. A descrição é conferida no editor antes da submissão, e a identidade da execução usa os IDs fixados do lote. Custom e modos desconhecidos de registros antigos conservam a comparação estrita. Não gere manualmente em paralelo na mesma conta durante a automação.

Tempo e ETA acompanham a execução musical. Recibos restaurados estabelecem a baseline; a estimativa só aparece após novos downloads suficientes. Parar é cooperativo: uma operação em andamento pode aguardar seu timeout, e um pedido já enviado ao site não é desfeito.

## Logs e diagnóstico

Abra **Logs e diagnóstico** para consultar atividade e erros, filtrar registros, copiar ou exportar um relatório TXT. Ele contém versão/build, ambiente, resumo da execução, métricas e rastreamentos. Pode incluir os prompts usados; não anexa cookies nem o perfil do navegador. Credenciais reconhecidas e caminhos pessoais são ocultados.

## Executar pelo código e gerar as distribuições

Para gerar o instalador 3.1, siga `installer/build/README.md`. Com as dependências locais e o Inno Setup preparados:

```powershell
.venv-local\Scripts\python.exe installer\build\build_setup.py --iscc .tools\InnoSetup\ISCC.exe
```

A entrega para o usuário é `dist\MusicFullBot_Setup_3.1.exe`. Os comandos abaixo servem ao desenvolvimento e às distribuições portáteis; os arquivos identificados como 1.4.1 são históricos.

O ambiente local validado no projeto é **Python 3.12.14**. Python 3.13 não deve ser apresentado como integralmente validado. Crie um ambiente novo no próprio computador; não reutilize `.venv` ou `.venv-local` transferidos de outra máquina.

```powershell
py -3.12 -m venv .venv-local
.venv-local\Scripts\python.exe -m pip install -r requirements-lock.txt
.\ABRIR_MUSICFULL.bat
```

Os comandos pressupõem que `.venv-local` seja um ambiente local novo. Os scripts preferem esse ambiente quando disponível.

- `GERAR_EXE.bat`: saída única em `dist\MusicFullBot.exe`. A cópia identificada desta entrega é `musicfullbot 2 exe\MusicFullBot-1.4.1.exe`.
- `GERAR_VERSAO_RAPIDA.bat`: saída portátil em `dist\MusicFullBot-Rapido\MusicFullBot.exe`. Extraia **a pasta inteira, incluindo `_internal`**, antes de abrir o EXE. O ZIP identificado como 1.4.1 é histórico e não contém a interface 3.1.

Ambos usam os mesmos módulos e recursos. Não copie apenas o EXE da versão rápida nem trate `MusicFullBot_PREVIA.zip` ou compilações antigas como a entrega atual. Alterar o fonte não atualiza executáveis já existentes.

```powershell
.venv-local\Scripts\python.exe -m unittest discover -s tests -v
.venv-local\Scripts\python.exe -m compileall -q main.py musicfull tools tests
.venv-local\Scripts\python.exe main.py --self-test-report .test-data\source-webview-smoke.json
.venv-local\Scripts\python.exe main.py --legacy-self-test-report .test-data\source-legacy-smoke.json
```

`--self-test-report` abre a janela WebView2 real com dados temporários, verifica recursos/catálogo/FFmpeg e fecha a aplicação; não conecta ao Musicful nem gera músicas. `--legacy-self-test-report` verifica separadamente a interface CTk histórica e não substitui a validação WebView2. O teste real só deve ser executado após a liberação de QA. `tools/check_live_simple.py --generate` é um teste real separado, exige login e consome créditos.

Windows 11 x64 é um destino de compatibilidade esperado: os [requisitos do Playwright](https://playwright.dev/python/docs/intro#system-requirements) declaram Windows 11 ou posterior, e os [requisitos do PyInstaller](https://pyinstaller.org/en/stable/requirements.html) declaram Windows 8 ou posterior. Isso não equivale a execução validada do MusicFull Bot no Windows 11. Consulte os testes finais de destino em `VALIDACAO.md`.
