# Validação da versão 3.1 — APROVADA em 23/11/2026

Versão **3.1.0**, build **2026.11.23-studio.1**. Pacote final: `dist/MusicFullBot_Setup_3.1.exe`, **114.492.917 bytes**, SHA-256 `3613bd0de928dcb9679634c0e3950225e7a71c2ef6c23d0649f87d2f878aabbe`.

| Verificação atual | Resultado e evidência |
| --- | --- |
| Aplicativo WebView2 compilado | Aprovado com CWD diferente, Python removido do PATH, dados isolados, exit 0 e stdout/stderr vazios. UI pronta em 2,6199 s; self-test interno 5,7704 s; processo 8,05 s nesta execução. |
| Intro e identidade | PNG natural de 256 px carregado, intro liberou a janela, ícone nativo verde `[105,241,20]`; logo/ondas e gradientes verificados no DOM/host. |
| Interface e biblioteca | Manrope variável 200–800 carregada, tema claro inicial e temas salvos, seis páginas, dois cards Brave/Chrome, prompt manual, modal, maximizar/restaurar, 2.100 prompts / 21 categorias / até 170 caracteres, FFmpeg e relatório local aprovados. |
| Limpar histórico | Ação pela UI e confirmação em dados temporários: registros removidos, bytes do WAV e recibos preservados. Nenhum histórico pessoal real foi limpo. |
| Driver de navegador | Playwright empacotado com Brave temporário em `about:blank`, abertura/fechamento aprovados em 2,417 s. |
| Setup final compilado | Escalas 100/125/150%, tema white-neon, Manrope privada e arraste sem alterar tamanho. Engine QA separado instalou o payload final; Concluir lançou e fechou o App final com intro e recursos aprovados. Registro QA removido, exit 0. |
| Ciclo nativo de atualização | Pacote-fixture anterior 3.0, atualização, atalhos literais, runtime, bloqueio com app aberto, cancelar/restaurar bytes exatos, tentar novamente, bloquear relocação, desinstalar preservando músicas/dados e cancelar instalação inicial aprovados. Esse ciclo testou a rotina nativa antes dos últimos ajustes exclusivamente visuais; o wrapper final repetiu instalação/abertura do payload final. |
| Testes complementares | Suíte registrada: 313 testes em 91,828 s; 72 verificações responsivas; intro com quatro cenários normais/reduced-motion/temas e três falhas/retry. |

Relatórios: `.test-data/studio-frozen-release-checks.json`, `.test-data/installer-3.1/frozen-c44fd1c33a1f41a4abf72ae31bbc9dfc/report.json` e `.test-data/installer-3.1/2a81c5f6345b49babdd1ff5bc313876a/report.json`. Hashes/tamanhos finais estão em `dist/VALIDACAO_3.1.txt` e no relatório de distribuição.

Limites e correções:

- A captura automática da janela por ferramenta visual falhou. Não se alega aprovação por screenshots do Windows; foram verificados DOM/WebView2, fonte, imagens, ações e controles nativos descritos.
- O harness antigo dos atalhos criou TEMP de 200 caracteres, perfil de 248 e subpasta de 266. O mesmo aplicativo instalado passou diretamente. Corrigiu-se somente o harness para usar TEMP curto descartável; ambos os links literais passaram e os arquivos originais permaneceram iguais por SHA-256.
- Não houve login, geração paga ou consumo de créditos no Musicful nesta rodada. Tempos são desta máquina e não garantem o mesmo desempenho em outros computadores.
- A máquina Windows disponível não representa VM limpa nem outra edição do Windows. Não há certificado Authenticode próprio no app/setup.
- Os artefatos e as evidências 3.0 foram preservados. O histórico abaixo descreve versões anteriores e não substitui a validação atual.

---

## Histórico de validações anteriores

# Atualização 1.4.1 — GYM, Funny/Comedy e retirada de Dia dos Namorados

Build: `2026.11.15-gym-comedy.1`. Evidências em `.test-data/gym-comedy/`.

- Os dois TXT foram comparados linha a linha ao JSON fornecido: 200 textos únicos, todos instrumentais/sem vocais e com 126–152 caracteres. Todos foram preservados literalmente, sem encurtar.
- Novas categorias: GYM / Motivação e Funny / Comedy, 100 prompts cada, cinco subestilos de 20 opções por categoria.
- Dia dos Namorados foi retirado da biblioteca ativa por solicitação do usuário. Catálogo padrão resultante: 2.100 prompts em 21 categorias. Os 2.000 registros Studio anteriores permanecem como recurso histórico; o carregador ativo filtra a categoria retirada.
- Duas artes novas geradas pelo ImageGen, otimizadas em 640×360. As 19 outras artes ativas permanecem; a arte antiga da categoria retirada está arquivada nos recursos, sem cartão ativo.
- A inclusão e a retirada usam registros de migração independentes, com backup anterior e retomada por hashes. Alterações, favoritos e exclusões fora da categoria retirada são preservados. Áudios, histórico e planos de execução não são apagados.
- 186 testes automatizados aprovados em 81,238 s, incluindo falha de gravação, recuperação de marcador, atualização única, preservação de dados e aposentadoria da categoria mesmo após inclusão prévia do pacote.
- Interface nas escalas CTk 1 e 1,5: 21 categorias alcançadas, buscas, prompts exatos, sorteio, janela, métricas e fechamento aprovados, sem erros de callback.
- O código existente da interface, navegador, geração, downloads, seletores, barra superior e otimizações de desempenho foi preservado por comparação de hashes. Alterações desta atualização se concentram nos catálogos, migração, imagens, versão e empacotamento.
- Os dois executáveis são conferidos por diagnóstico isolado e comparação do código empacotado. Consulte `packaged-checks.json` e `package-integrity.json` da atualização; os hashes de entrega constam em `MANIFESTO-1.4.1.json`.
- Nenhuma geração real ou consumo de créditos foi necessário. Os limites de plataforma, captura visual e memória da validação anterior continuam sendo limites conhecidos; não foi alegada uma nova correção geral de desempenho nesta atualização de conteúdo.

---

# Histórico de validação — versão 1.4.0

Referência final: 15/11/2026. Build lógico iniciado em 14/11: `2026.11.14-studio-catalog.1`. Evidências locais ficam em `.test-data/catalog-studio/`; resultados históricos permanecem identificados separadamente.

## Escopo da 1.4.0

- Catálogo de fábrica em `prompt_catalog_v2.json`: 2.000 registros, 20 categorias × 100, cada descrição com até 170 caracteres e até 170 unidades UTF-16. Os títulos DropBot selecionados conservam seus nomes; os arquivos legados de 29 e 2.800 registros permanecem como recursos de migração.
- Vinte artes distintas, cards/seletores compactos, pesquisa e reorganização por largura/altura. Banner do fone ausente; barra superior, navegação, ações, métricas e diagnóstico continuam sendo controles reais.
- Referências de frequência de 174 a 963 Hz, incluindo as referências criativas solicitadas. O prompt não garante que o áudio gerado contenha uma frequência exata; não há validação espectral nem promessa médica/terapêutica.
- Inicialização da automação sob demanda e redução do trabalho desnecessário na abertura. Qualquer ganho numérico depende das medições abaixo.
- Migração com backup anterior, preservação de edições/favoritos/exclusões e proteção contra gravações concorrentes. Nenhuma nova geração real é necessária para validar a interface ou a persistência.

## Resultados finais locais

| Verificação | Resultado | Evidência |
|---|---|---|
| Versão/build | 1.4.0 / 2026.11.14-studio-catalog.1 | Diagnóstico dos seis processos empacotados |
| Suíte completa | 174 testes aprovados em 66,745 s | `unit-final.log` |
| Sintaxe e dependências | compileall aprovado; pip check sem incompatibilidades | Rodada final da suíte |
| Interface 1 / 1,5 / 2 | Navegação, 20 categorias, seleção, buscas, janela, métricas e fechamento aprovados | `ui-1.json`, `ui-1.5.json`, `ui-2.json` |
| Janela maximizada | Área cliente 0,0–1920,1030, sem revelar a janela traseira; restauração preservada | Três relatórios de escala |
| Formulário em 1080p | Todo visível na escala de widgets 1; escalas ampliadas usam rolagem | `ui-1.json` |
| Diagnóstico | Filtros, exceções, exportação, persistência e clipboard simulado aprovados | `diagnostics.json` |
| Falhas de abertura | Quatro fases isoladas; worker/handler liberados; stderr vazio | `startup-failures.json` |
| Salvamento conflitante | Edição externa preservada; recuperação local e fechamento exercitados | Testes de storage e helpers da interface |
| Código-fonte | Abertura, recursos, FFmpeg, exportação e fechamento aprovados | `source-smoke.json` |
| EXE único e pasta rápida | Três execuções de cada formato, todas aprovadas; stdout/stderr vazios | `distribution-performance.json` |
| Conteúdo dos executáveis | Entrada e sete módulos comparados ao código; catálogo e 20 artes conferidos; recursos sem perfil de usuário | `package-integrity.json` |
| Retenção dos seletores | 100 popups vivos após GC antes; zero depois; dois registros de escala limitados à raiz | `popup-memory-before.json`, `popup-memory-after.json` |
| Navegação prolongada | 600,12 s / 4.945 operações / zero erros funcionais, de callback ou encerramento | `desktop-soak.json` |
| Memória do aplicativo completo | WS privado 81,45→102,31 MB; crescimento ainda observado, sem atribuição conclusiva | `desktop-soak.json`; análise complementar separada |
| Metas de latência de 250 ms | Não atingidas para p95 de abas/categorias na última rodada; controles e caches passaram | `performance-final-observed.json` |
| Captura visual integral | Ferramenta falhou com `FrameArrived timed out: timed out waiting on channel`; nova seleção também terminou em `window capture timed out: timed out waiting on channel` | Não alegar comparação integral por screenshot |
| Windows 11 x64 real | Não executado; destino esperado de compatibilidade | Validar no computador de destino |
| Monitor 4K real | Não executado; escalas CTk não equivalem a monitor 4K | Dimensões reais nos relatórios |
| Geração real nesta atualização | Não executada; não consumiu créditos Musicful | Automação anterior preservada e testes controlados |

## Desempenho observado e seus limites

A rodada final observacional mediu abertura pelo código de 4,95 s, abas com mediana de 154 ms e p95 de 490 ms, categorias com mediana de 28,8 ms e p95 de 478 ms. A mediana anterior de categorias era 152 ms; a consulta ao grupo de prompts e a reutilização dos cards também melhoraram. A última medição não permite afirmar que todas as abas ficaram mais rápidas. Os limites internos de 250 ms foram preservados e a falha foi registrada; não foram aumentados para aprovar a entrega.

As duas distribuições foram alternadas três vezes na mesma máquina, com cache não controlado. O tempo total externo do autoteste (inclui FFmpeg, exportação e pausa intencional de 1,5 s) teve mediana de 10,82 s no EXE único e 8,11 s na pasta rápida. A estimativa de processo até UI utilizável foi 7,78 s e 5,26 s respectivamente. Essa estimativa subtrai a fase interna do autoteste; não é uma marcação externa exata de primeiro frame nem um teste de cache frio. Dados brutos e método: `distribution-performance.json`.

O comparativo isolado confirmou duas retenções corrigidas: tipos nativos locais criavam entradas permanentes no cache de `ctypes.POINTER`, e janelas de popup destruídas permaneciam nas duas tabelas de escala do CustomTkinter 5.2.2. Após 100 ciclos, os popups vivos após GC caíram de 100 para zero; a memória Python retida medida pelo tracemalloc caiu de 1.651.875 para 44.791 bytes (97,3%). Fontes voltaram à baseline e comandos Tcl permaneceram estáveis. Isso não equivale a uma redução de 97,3% no consumo total do programa.

A rodada completa sem tracer ainda apresentou aumento de memória privada, embora os contadores de widgets/imagens/caches permanecessem limitados e não houvesse travamentos. O crescimento total não foi atribuído apenas às duas retenções corrigidas nem ao harness. Dez minutos de estabilidade funcional não comprovam ausência de vazamentos ou estabilidade por dias. O encerramento e a atualização de versões continuam preservando os dados locais.


A atribuição complementar de 90,07 s/601 operações iniciou tracemalloc somente após aquecimento. Após GC, o aumento Python rastreado foi 284.512 bytes, frente a 10,49 MB de WS sob instrumentação. Fontes, imagens, registros de escala e recursos GDI/USER ficaram limitados; comandos Tcl não cresceram. Os itens Canvas variaram de 2.046 para 2.670 com estados visuais diferentes, o que não comprova retenção contínua. Não surgiu causa restante clara para outra correção mínima. O crescimento nativo permanece sem atribuição conclusiva; não é correto prometer memória constante. Evidência: `full-memory-attribution.json`.

O início rápido deve ser comparado sob condições registradas: mesma máquina, distribuição identificada, primeira abertura ou cache aquecido, instante inicial e instante em que a janela fica utilizável. Não inferir ganho apenas pelo formato de empacotamento nem publicar uma estimativa como medição.

## Persistência e migração — cobertura verificada

A revisão focada está em `.test-data/catalog-studio/storage-review.json`. Os testes documentados usam `TemporaryDirectory`, dados explicitamente isolados e processos auxiliares próprios. O relatório detalha as execuções parciais; ele não substitui a contagem consolidada da suíte completa.

Foram exercitados:

- Instalação nova, migração de biblioteca histórica e importação parcial contendo um registro Studio; favoritos e textos pessoais continuam reconhecidos.
- Falha ao gravar marcador, falha ao publicar biblioteca, backup interrompido, cópia prévia inválida e retomada pelo recibo de migração sem selecionar novamente os prompts.
- JSON/schema inválidos em biblioteca, registro de pacotes, configurações, histórico, recibos e arquivos de execução/lote: a migração aborta preservando os bytes.
- Biblioteca instalada ausente ou registro Studio ausente sem recibo próprio: não há reconstrução silenciosa de opções excluídas.
- Duas threads e dois processos concorrentes, bloqueio com timeout, liberação do bloqueio após encerramento abrupto e gravações atômicas concorrentes no Windows.
- Instância com biblioteca antiga salvando apenas configurações; importação substitutiva; conflito entre duas edições; mesclagem de configurações em campos distintos.
- Inclusões e exclusões concorrentes do histórico, recibos que impedem reaparecimento de registros e preservação de `pending_generation.json`/`execution.json`.
- Continuidade dos testes legados de lotes, contadores, retomada, troca de destino/meta e Parar.

O backup Studio é `library.before-musicfull-studio-v2.json`, publicado completo e sem substituir a primeira cópia. O recibo `library-migration-musicfull-studio-v2.json` permite distinguir um commit interrompido de uma importação parcial. A biblioteca é persistida antes de marcar o catálogo como aplicado.

`StorageConflictError` preserva a edição local em memória e a revisão mais recente no disco. A interface registra a falha, preserva uma cópia recuperável e encerra mesmo que o salvamento final falhe; esse caminho foi exercitado nos testes de helpers. Os bloqueios coordenam versões atualizadas; versões antigas que ignoram esse protocolo devem permanecer fechadas durante a atualização.

A migração possui recibo próprio. O salvamento de vários JSONs independentes não é um único commit global de sistema de arquivos. Uma edição externa durante uma migração interrompida exige conciliação explícita; a aplicação não deve adivinhar qual versão do usuário substituir. Falha de hard link/fsync aborta a migração; perda física de energia não foi ensaiada.

A inspeção do perfil real nesta revisão foi somente agregada e de leitura: não houve execução de `Store`, gravação, bloqueio ou migração do perfil real por esses testes. Uma observação agregada descreve o estado encontrado, sem atribuir alterações a uma execução específica.

## Empacotamento e privacidade

Duas saídas compartilham recursos e módulos:

| Saída | Comando | Conteúdo que deve ser entregue |
|---|---|---|
| EXE único | `GERAR_EXE.bat` / `MusicFullBot.spec` | `dist\MusicFullBot.exe` |
| Pasta rápida | `GERAR_VERSAO_RAPIDA.bat` / `MusicFullBotFast.spec` | Toda `dist\MusicFullBot-Rapido`, incluindo `MusicFullBot.exe` e `_internal` |

Os recursos necessários incluem o catálogo Studio, `presets.json`, o pacote histórico de 2.800, seletores, artes e FFmpeg. A geração pelo BAT deve delegar ao SPEC compartilhado, sem regenerá-lo por um CLI que omita recursos.

A revisão estática não encontrou inclusão explícita de perfil de navegador, cookies, sessões ou dados pessoais na lista de recursos. Os artefatos finais, versão/build, módulos e recursos foram conferidos; os hashes das cópias efetivas constam no manifesto de entrega. Não distribuir ambientes `.venv`, dados de teste ou pastas de usuário junto do programa.

O EXE contém o runtime Python; Brave instalado, internet e acesso/créditos próprios no Musicful continuam necessários. A versão rápida não é um EXE único: copiar somente seu executável perde dependências.

## Limites dos testes

Testes de centenas/milhares de arquivos utilizam adaptadores, DOM e áudio controlados. Não representam centenas/milhares de gerações reais nem consomem créditos. Um `--self-test-report` aprovado comprova apenas os itens exercitados pelo diagnóstico: abertura/fechamento, recursos, biblioteca, FFmpeg e funções locais verificadas.

Parar e fechar são cooperativos. Operações em andamento e limites externos podem atrasar a resposta; nenhum prazo absoluto de encerramento deve ser prometido sem um mecanismo e ensaio que o garantam. Requisições já enviadas ao Musicful não são canceladas retroativamente.

Continuam dependendo de validação específica: sessão expirada, falta de créditos, falhas/variações do serviço, execução real longa, ordenação/paginação do site, integração completa no computador de destino e interrupção física entre a publicação do MP3 e seu recibo. Alterações no site exigem nova inspeção dos seletores reais.

Windows 11 x64 é um destino de compatibilidade esperado; não foi executado nesta entrega. As fontes oficiais conferidas nesta rodada são os [requisitos do Playwright](https://playwright.dev/python/docs/intro#system-requirements), que declaram Python 3.8+ e Windows 11+, e os [requisitos do PyInstaller](https://pyinstaller.org/en/stable/requirements.html), que declaram Windows 8+. O lock utiliza Playwright 1.64.0 e PyInstaller 6.22.3. Os registros históricos abaixo ocorreram em Windows 10 build 19045 / Python 3.12.14; uma execução local observada ou um mock de plataforma não equivale à validação no Windows 11.

## Histórico resumido — 1.3.3, em 01/11/2026

A correção de Simple tratou `.song-style` como resumo informativo quando Simple + Instrumental estavam confirmados. A descrição exata continuou sendo conferida no editor antes do único clique, com hash registrado. IDs do primeiro par ficam fixos; alterações de IDs, baseline/recibos incompatíveis ou corrupção da descrição registrada bloqueiam o lote. Custom e modo desconhecido mantêm a comparação estrita.

Foram registrados 109 testes automatizados aprovados em 36,851 s. A reprodução local do caso de estilos resumidos preservou seis arquivos e completou uma meta simulada de 30 com os mesmos IDs pendentes, sem reenviar aquele par. Esses resultados usam dados controlados e não comprovam geração real de 30 músicas.

O diagnóstico isolado do EXE 1.3.3 confirmou abertura/fechamento, biblioteca então vigente de 2.829, FFmpeg e exportação. Não houve geração real nem consumo de créditos nessa correção. Evidências históricas: `.test-data/simple-style-fix/`. Esse resultado não valida os executáveis 1.4.0.

## Histórico real preservado — 30/10/2026

Houve um teste completo pelo aplicativo após a mudança para **AI Music / Simple / Instrumental**, com o prompt **Cozy Vinyl Night**: duas faixas novas geradas, dois MP3 baixados e decodificados integralmente pelo FFmpeg, métricas finais **2 geradas / 2 baixadas / 0 pendentes / 0 falhas**, em aproximadamente 77 segundos. Arquivos e relatório: `.test-data/live-simple/`.

O teste real ocorreu antes do redesign daquele período; o redesign não consumiu outra geração. Na etapa de 30/10 foram registrados 48 testes locais aprovados e verificações de interface em escalas de widgets simuladas. A janela solicitada em 4K foi limitada pelo Windows a 3524×1061; isso não foi teste de monitor 4K real. A comparação integral por screenshot ficou pendente por timeout de captura.

Os números históricos de 29 prompts, depois 2.829 e 14 categorias pertencem às distribuições anteriores. A instalação nova da 1.4.0 usa o catálogo de fábrica de **2.000 prompts / 20 categorias**; bibliotecas pessoais migradas podem conter registros adicionais. O teste real de 30/10 e os diagnósticos antigos não substituem a validação final desta entrega.
