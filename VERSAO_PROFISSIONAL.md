> Documento histórico de implementação. Para a versão 3.1, requisitos, instalação e navegadores disponíveis, consulte `LEIA-ME.md` e `installer/build/README.md`. O fluxo de geração permanece descrito abaixo; este histórico não declara validação do pacote 3.1.

# MusicFull Bot — execuções grandes e nova interface

## Atualização de 30/10/2026

A geração automática utiliza exclusivamente Simple com Song Description e Instrumental confirmado. O código não altera os prompts nem preenche letras. Os seletores foram inspecionados no editor real e o teste completo pela interface baixou duas faixas MP3 validadas.

O novo visual usa ícones desenhados, navegação lateral, categorias adaptáveis à largura e ações fixas com progresso. Os contadores mostram faixas prontas, arquivos validados, restante da meta e falhas de operação, preservando o estado na retomada. Configurações permite escolher brave.exe. A janela aceita redimensionamento a partir de 960×720.

## Quantidade de faixas

O aplicativo aceita qualquer quantidade inteira positiva, sem teto definido no código: 10, 20, 30, 100, 1000 e outros valores. Créditos, disponibilidade e restrições do Musicful continuam sendo os limites reais da geração.

O robô trabalha em lotes sequenciais. No fluxo atualmente confirmado, cada Create Song produz duas faixas. Ele aguarda a minutagem das duas, baixa em MP3, valida o conteúdo e continua até atingir a quantidade de arquivos solicitada. Somente arquivos salvos e validados entram no progresso.

Para metas ímpares, o último lote pode produzir uma faixa excedente. O robô baixa apenas o que falta; a faixa extra permanece na conta e é informada na atividade.

## Interrupção e retomada

O progresso da execução inteira é registrado em `execution.json`, no diretório de dados do aplicativo, e o lote atual fica em `pending_generation.json`. O registro mantém pasta, quantidade, faixas salvas e plano de prompts.

Em caso de falha ou fechamento sem clicar em Parar, é possível retomar com a mesma pasta e quantidade. Os arquivos já registrados não são baixados de novo. O lote pendente é aguardado sem outro clique em Create Song. O plano original de prompts é preservado durante essa retomada.

**Parar encerra a tarefa**, preserva as músicas e arquiva o registro do lote. O próximo Iniciar usa a pasta, quantidade e prompt selecionados, com uma nova contagem. Isso também permite liberar tarefas antigas que ficaram marcadas como em andamento. Se ainda houver música sendo processada no site, o robô aguarda sua conclusão antes de enviar uma nova geração; essas faixas anteriores não contam para a nova meta.

Escolher outra pasta ou quantidade e clicar em Iniciar também inicia uma tarefa nova diretamente, sem exigir Parar ou retornar à pasta antiga. Os recibos da tarefa anterior são arquivados e seus arquivos permanecem intactos.

Um clique de geração com resultado incerto não é repetido automaticamente. Falhas de sessão, créditos ou interface são mostradas ao usuário para revisão.

## Identidade visual

A interface usa uma identidade musical própria, sem o mascote antigo. O logo original fornecido permanece preservado nos arquivos locais de referência, mas não faz parte da marca utilizada pela nova interface ou da distribuição atualizada.

O visual usa fundo escuro, painéis discretos e verde como cor principal, tomando o Musicful como referência. O status tem um ponto azul piscante durante a espera e verde durante a atividade, mantendo o texto estável. O histórico apresenta arquivo, data, categoria, local e prompt em português.

## Verificação

O usuário confirmou que o fluxo real pelo aplicativo gerou e baixou todas as faixas de seu teste. As mudanças desta versão são verificadas separadamente com testes locais de lotes, retomada e interface. Os testes de grandes quantidades não consomem créditos e não representam uma geração real de 1000 músicas no Musicful.

Consulte `VALIDACAO.md` para os resultados exatos da entrega e os pontos ainda pendentes.
