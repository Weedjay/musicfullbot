# MusicFull Bot

Aplicativo desktop para Windows, desenvolvido por **Sebastian Freitas**, para organizar prompts, gerar músicas no Musicful e baixar os arquivos MP3 na pasta escolhida.

Este repositório contém o código-fonte, a interface, os recursos visuais, os catálogos de prompts, os testes e os scripts de compilação do aplicativo e do instalador.

## Baixar o aplicativo

[**Baixar MusicFull Bot 3.2.3 para Windows x64**](https://github.com/Weedjay/musicfullbot/releases/download/v3.2.3/MusicFullBot_Setup_3.2.3.exe)

[Ver atualizações e arquivos da versão 3.2.3](https://github.com/Weedjay/musicfullbot/releases/tag/v3.2.3).

1. Feche o MusicFull Bot, caso esteja aberto.
2. Baixe e execute `MusicFullBot_Setup_3.2.3.exe`.
3. Siga as etapas do instalador e abra o aplicativo pelo atalho criado.
4. Entre na sua conta do Musicful pela aba integrada, escolha o prompt, a quantidade de faixas e a pasta de destino.

Não é necessário instalar Python para usar o instalador. Para gerar músicas, é necessário ter uma conta no Musicful com acesso e créditos disponíveis. Configurações, sessão, histórico e músicas existentes são preservados na atualização. A pasta inicial de músicas é `Documentos/MusicFull Bot/songs`; o destino pode ser alterado no aplicativo.

## Trabalhar no código

Use Windows x64 com Python 3.12. O aplicativo usa PyWebView/WebView2 para a janela desktop, HTML/CSS/JavaScript para a interface e Python/Playwright para a automação.

```powershell
git clone https://github.com/Weedjay/musicfullbot.git
cd musicfullbot
py -3.12 -m venv .venv-local
.\.venv-local\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv-local\Scripts\python.exe main.py
```

O Windows precisa ter Microsoft Edge WebView2 Runtime Evergreen e .NET Framework 4.8 ou posterior. A aba integrada do Musicful usa WebView2; os modos externos e alguns testes de navegador usam Brave ou Google Chrome instalado. Cada desenvolvedor faz seu próprio login: perfis de navegador e dados de usuários não fazem parte do repositório.

Leia [DEVELOPING.md](DEVELOPING.md) para conhecer a arquitetura, abrir a prévia, executar os testes e gerar o Setup. `musicfull/version.py` identifica a versão atual: **3.2.3**, build **2026.11.26-editor-layout.1**.

## Organização

| Caminho | Conteúdo |
| --- | --- |
| `main.py`, `ABRIR_MUSICFULL.bat` | Entrada do aplicativo |
| `musicfull/` | Janela nativa, bridge, automação, armazenamento e diagnóstico |
| `musicfull/web_assets/` | Interface HTML/CSS/JavaScript, fontes e ícones |
| `assets/` | Logos, imagens e recursos das categorias |
| `presets.json`, `prompt_*.json` | Catálogos e migrações de prompts |
| `musicful_selectors.json` | Configuração dos seletores do site |
| `tests/`, `tools/` | Testes e ferramentas de desenvolvimento |
| `installer/` | Interface do Setup, engine Inno Setup e scripts de build |
| `MusicFullBot*.spec`, `requirements*.txt` | Empacotamento e dependências |
| `experiments/musicful-integrado/` | Protótipo histórico da integração e testes isolados |
| `release-backups/` | Cópias históricas de fontes, artes e metadados |

O catálogo de fábrica tem 2.100 prompts em 21 categorias. O programa também aceita prompts manuais e biblioteca pessoal.

## Versão 3.2.3

- Correção da preparação Simple/Instrumental em áreas menores.
- Instrumental permanece ligado ao trocar de prompt.
- Aba Musicful ampliada para toda a área disponível do workspace.
- Fechamento automático do banner Black Friday pelo seu botão X.
- Mensagens de preparação mais claras e detalhes em Logs e diagnóstico.
- Mantidas as melhorias de segundo plano, tela cheia e abertura preta com logo verde.

SHA-256 do instalador publicado:

```text
36b949aa471906742beb3a9301f536022a09358b167777b88f000b9e2676dd8a
```

As dependências e os recursos de terceiros mantêm suas próprias licenças. Preserve os avisos e os arquivos de licença presentes no projeto e nos pacotes utilizados.
