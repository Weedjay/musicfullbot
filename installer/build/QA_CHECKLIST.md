# Evidências de entrega do instalador 3.1

Este documento lista o que conferir. Uma etapa só está concluída quando o relatório correspondente existe, indica sucesso e pertence aos hashes da entrega final. Testes com fixtures não comprovam uma instalação real. Os scripts de build não instalam nem desinstalam o produto.

| Verificação | Evidência a conferir |
| --- | --- |
| Código, paths e privacidade do empacotamento | `python -m unittest discover -s installer/build/tests -v`. Testes usam temporários, sem COM ou GUI real. |
| Payload completo e atual | `installer/build-output/app-inventory.json`: hashes dos JSON e artes coincidem com fontes, Python/Tcl/Tk/Node/FFmpeg presentes, zero arquivos pessoais pela política de paths. |
| Setup final atual | `installer/build-output/build-report.json`: `success: true`, `final_setup_built: true`, hash e tamanho do arquivo final em `dist`. Um relatório `app-only` não encerra esta etapa. |
| Caminho novo e fallback | Testes do controller/frontend: padrão `SystemDrive/MusicFull Bot`, fallback per-user somente se padrão intocado e sem permissão; destino personalizado e instalação registrada preservados. Abrir o setup não cria pastas. |
| Destino padrão das músicas | Testes de paths/storage e QA nativa: `Documentos/MusicFull Bot/songs`, Documentos redirecionado respeitado, destino salvo mantido, conteúdo e pasta preservados ao desinstalar. Na QA real, Documentos fica sob QAroot. |
| Instalação QA nova | Relatório de `tools/check_installer.py` com engine compilado separadamente com `/DQA_MODE`: AppId QA, registro e atalhos sob QAroot. |
| Atalhos reais do instalador | `shortcut-report.json`: dois links, target/WorkingDirectory/ícone corretos, argumentos originais vazios, links originais com SHA-256 preservado. |
| Abertura literal de `.lnk` | Mesmo relatório, modo `execute-diagnostic-clones`: `opened_literal_lnk`, código 0, `ui_opened_and_closed` e `isolated_data`. Uma inspeção sem `--execute` não cobre esta etapa. |
| Janela WebView2 real | `main --self-test-report`: interface=webview2, versão 3.1.0, dados isolados, 2.100 prompts, 21 categorias, imagens/fontes e fechamento do worker. O teste CTk legado não atende a esta etapa. |
| Requisitos ausentes | Fixtures do detector: Runtime inexistente/0.0.0.0 e .NET anterior a 4.8 devem bloquear com mensagem e link oficiais; nenhum download/instalação automático. |
| Recursos sem Python no PATH e CWD arbitrário | Etapa `installed-runtime` do QA nativo e seu relatório do self-test, incluindo fechamento do worker. |
| Brave e Playwright empacotado | Etapa `installed-browser` com `--browser`: perfil descartável, `about:blank`, driver iniciado, navegador fechado; nenhum login ou música gerada. |
| App aberto impede atualização | Etapa `running-app-blocked`, código 7, sem encerramento forçado de aplicativo. |
| Cancelamento e recuperação | Etapas `upgrade-cancel` e `fresh-partial-cancel`, com cancelamento confirmado e hashes anteriores preservados após recuperação. |
| Atualização sem duplicação | Etapa `upgrade-retry`: sucesso, dois atalhos e um desinstalador; conferir manifesto de arquivos instalados com paths reais. |
| Desinstalação preserva dados | Etapa `uninstall-preserves-personal-data`: AppId QA removido, atalhos QA removidos, arquivos de música/histórico fixture preservados. |
| Interface do setup compilado | Self-test do wrapper frozen com relatório e fechamento automático. Não equivale a testar somente `installer/ui.py` em Python. |
| Fontes da entrega | `source-report.json` e `SOURCE-MANIFEST.json` dentro do ZIP, após congelamento das fontes; hash final, seleção sem builds/venvs/perfis/releases. |

Os testes QA usam diretórios controlados e um AppId diferente do produto. Não executar engine de produção para simular cancelamentos ou desinstalações no perfil real. Uma validação executada no Windows disponível não deve ser descrita como teste em outra versão do Windows ou em uma VM limpa.

Não há assinatura Authenticode própria configurada. O compilador oficial possui assinatura do fornecedor da ferramenta; isso não assina automaticamente o aplicativo nem o setup produzido.
