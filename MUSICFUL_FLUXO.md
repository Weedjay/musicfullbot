> Documento histórico de implementação. Para a versão 3.1, requisitos, instalação e navegadores disponíveis, consulte `LEIA-ME.md` e `installer/build/README.md`. O fluxo de geração permanece descrito abaixo; este histórico não declara validação do pacote 3.1.

# Fluxo atual — Simple com Instrumental — 01/11/2026

## Correção 1.3.3 — estilo gerado e identidade do lote

O log recebido mostrou uma descrição de 134 caracteres e `.song-style` de 29 caracteres. A página pública da faixa `55419233751105542` foi inspecionada em leitura: `Christmas, instrumental, cozy` aparece em um `span` dentro de `song-style song-style--pc`. Esse campo é o estilo exibido pela faixa, não um eco garantido do Song Description.

Em Simple + Instrumental, a comparação literal desse campo foi substituída pela conferência prévia do editor e pelos IDs fixos do lote. O journal novo registra o SHA-256 do texto conferido antes do clique. A primeira lista completa de IDs é fixada antes da espera das durações; não pode ser substituída em novas observações ou na retomada. Alterações no registro e IDs ambíguos interrompem a execução. Estilos diferentes ficam registrados como INFO. Lotes Simple antigos mantêm sua conferência e IDs históricos; Custom e modo desconhecido mantêm a comparação estrita de Styles.

Regressão local reproduziu o cenário com seis arquivos preservados e o par pendente do log, continuando até 30 sem gerar novamente aquele par. Foram simulados DOM e áudio; a contagem, retomada e gravação dos arquivos usaram o código real. Não representa geração real de 30 músicas nem captura de payload/IDs por API do Musicful.

O editor real foi inspecionado no Brave usando o perfil local do aplicativo. O modo Simple usa:

- Aba Simple: `button.functional-tabs__button:text-is('Simple')`, estado `aria-pressed="true"`.
- Song Description: `.basic-form-description textarea.el-textarea__inner`. O placeholder muda; não é usado como seletor.
- Instrumental: `.instrumental-switch input[role='switch']`, confirmado por `checked` e `aria-checked="true"`. O clique só ocorre se estiver desativado.
- Create Song: `button.basic-form-submit`.

O preparo aguarda duas verificações estáveis do prompt e Instrumental. Se o editor descartar os valores, tenta corrigir até três vezes. Há nova conferência depois da captura dos IDs existentes e antes da submissão. Um registro é salvo antes do único clique em Create Song; resultados incertos são retomados sem nova geração. Custom e Lyrics não são usados nas novas gerações.

Teste completo pela interface do aplicativo: prompt Cozy Vinyl Night, duas faixas novas, download MP3 e decodificação integral pelo FFmpeg. Resultado: 2 geradas, 2 baixadas, 0 pendentes, 0 falhas, aproximadamente 77 segundos. Arquivos em `.test-data/live-simple/mp3`, relatório em `.test-data/live-simple/report.json`. Registros do teste ficaram separados do histórico pessoal; o perfil Brave local foi utilizado sem copiar sessões.

A identificação dos cartões, espera das duas durações, seleção MP3 visível, numeração sem sobrescrita e retomada foram preservadas. A única troca no método de download é o campo usado para fechar um menu anterior: Song Description substitui Styles.

## Registro histórico — Custom — 17/10/2026

O fluxo abaixo documenta a versão anterior; não é utilizado para novas gerações automáticas.

O usuário entrou manualmente no Musicful pelo navegador e explicou o primeiro passo:

1. Permanecer em AI Music (`/ai-music-generator/`).
2. Colar o prompt em Styles.
3. Clicar no botão verde Create Song.

Controles confirmados no DOM visível:

- Lyrics: `textarea.native-custom-textarea__inner`, vazio na inspeção.
- Styles: `textarea[placeholder='Describe what you want your song to sound like']`.
- Create Song: `button.custom-form-submit`, inicialmente desabilitado com Styles vazio.
- Faixas existentes: `.song-info`, com link `.song-info-link` para `/song/ID/`.
- Ação de download: `.download-trigger` dentro do cartão da faixa.
- Menu de download: MP3, WAV, MIDI e Lyric Video. Item MP3: `.song-download-item` contendo o texto MP3.

Foram vistas duas faixas antigas; nenhuma foi utilizada como resultado da execução de teste.

## Teste real autorizado pelo usuário

Prompt: `lofi chill beat, warm vinyl, soft piano, jazzy chords, dusty drums, relaxed tempo, nostalgic mood, cozy night vibe, instrumental`.

Lyrics permaneceu vazio. Uma solicitação criou dois cartões novos:

- 55084784655912966, duração exibida 3:01, salvo localmente como `Teste Musicful\2.mp3` (2.899.437 bytes).
- 55084784655912967, duração exibida 2:57, salvo localmente como `Teste Musicful\1.mp3` (2.829.165 bytes).

Os IDs foram observados imediatamente nos cartões pendentes via `data-testid="desktop-song-card-ID"`, com classe `is-pending` e porcentagem de andamento. Ao concluir, essa classe foi removida e apareceram a duração e a ação de download.

Um redirecionamento para preços com referência a WAV ocorreu durante a inspeção; nenhum plano foi contratado. Após retornar, o MP3 foi selecionado com captura explícita do evento de download e funcionou. Os dois arquivos passaram pela decodificação completa do FFmpeg e foram copiados pela função de numeração do aplicativo, sem sobrescrita.

`validated` foi habilitado com os seletores observados. Pendente: uma execução completa comandada pelo aplicativo, com login no perfil próprio do Brave; lotes maiores, erros e interrupções. O teste do navegador não constitui teste integral do worker do aplicativo.
