# Backend do instalador 3.0.0

`musicfull.iss` é um instalador Inno Setup real por usuário. A interface visual
chama o mecanismo em modo muito silencioso; o frontend empacotado também funciona
sem Python instalado. O engine não inicia o aplicativo ao terminar.

## API do frontend

```python
from installer.engine import run_install, launch_installed_app

# Executar numa thread, sem chamadas Tk no callback:
result = run_install(
    install_dir, desktop_shortcut=True,
    event_callback=status_queue.put, cancel_event=cancel_event,
    allow_default_fallback=default_destination_untouched,
)
# Apenas ao clicar Concluir, se result.success e a opção estiver marcada:
launch_installed_app(result.app_path)
```

`cancel_event` é um `threading.Event`. Marcar o evento solicita cancelamento;
continuar aguardando `run_install` retornar. Não terminar a thread/processo à
força. O callback recebe `InstallEvent` imutável, com `phase`, `message`,
`percent` (inteiro ou `None`), `current`, `total`, `cancelable` e
`native_operation`. `None` significa operação indeterminada. Desabilitar o botão
quando `cancelable=False`. A sequência entregue ao callback é crescente, incluindo
as fases Python de backup/restauração; o diário nativo tem sua própria sequência.

`InstallResult` contém `exit_code`, `success`, `cancelled`, `app_path`, `log_path`,
`message`, `status_path`, `session_dir` e `restart_required`. Sucesso exige código
**zero**, evento nativo `ssDone`, manifesto com AppId/versão/protocolo corretos e
todos os arquivos listados presentes. `3010` não libera a tela de sucesso.
Pedido de cancelamento durante `run_install` impede resultado de sucesso até a
reversão ser confirmada. Fechar a janela depois de um resultado de sucesso já
confirmado mantém o aplicativo instalado.

Os logs ficam em `%LOCALAPPDATA%\MusicFull Bot\installer-logs\setup-*`;
se esse local não for gravável, há fallback para uma sessão exclusiva em TEMP.
O caminho exato sempre acompanha o resultado. Em QA ficam em `qa_root\logs`.

## Identidade e caminhos

- Versão: `3.0.0`.
- AppId: `{B604FA9D-4822-4AFA-B881-858BDE571738}`.
- Chave: `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B604FA9D-4822-4AFA-B881-858BDE571738}_is1`.
- Mutex do aplicativo: `Local\MusicFullBot.Application`.
- AppUserModelID dos atalhos: `MusicFullBot.Desktop`.
- Padrão fresh: `SystemDrive\MusicFull Bot` (normalmente `C:\MusicFull Bot`);
  `default_install_dir()` primeiro prefere `InstallLocation` registrado e não
  cria nem testa pastas ao abrir a interface. Relocação de atualização é bloqueada.
- Source engine: `installer\build-output\setup-engine.exe`.
- Frontend congelado: `_MEIPASS\engine\setup-engine.exe`.

Somente após clicar Instalar, com `allow_default_fallback=True` e o default fresh
intocado, há um probe de gravação que remove seu próprio arquivo e as pastas vazias
que criou. Sem permissão, o fallback é `%LOCALAPPDATA%\Programs\MusicFull Bot`,
sem UAC/admin, acompanhado de evento `destination-fallback` e `app_path` real no
resultado. Caminho customizado/explicitamente escolhido e instalação registrada
nunca recebem fallback automático.

O atalho de desktop é opt-in, conforme `/TASKS=desktopicon` ou `/TASKS=`.
Menu Iniciar e desinstalação são registrados por usuário. Não há remoção recursiva
de `{app}` nem instalação/exclusão de DATA, perfis ou músicas. Pastas desconhecidas
não vazias, raiz, pasta do Windows e caminhos que abrangem DATA são rejeitados.

O Inno cria `Documentos\MusicFull Bot\songs` com duas entradas `[Dirs]` marcadas
`uninsneveruninstall`. A pasta e as músicas permanecem depois da desinstalação.
`{userdocs}` respeita o redirecionamento de Documentos. QA usa exclusivamente
`qa_root\personal\Documents\MusicFull Bot\songs`. O marcador nativo registra
`SongsDirectory` e usa um template UTF-16 com BOM, evitando perda em nomes Unicode.
`read_install_marker(directory) -> ConfigParser`, exportado por `installer.engine`,
aceita esse formato e o UTF-8/ASCII anterior sem replicar heurísticas nos testes.

O aplicativo deve criar o mutex durante sua execução. O controller verifica sua
existência antes de iniciar. Inno verifica novamente e usa Restart Manager para
arquivos em uso, com fechamento automático/forçado e reinicialização desabilitados
na linha de comando. Arquivos bloqueados causam falha, nunca encerramento silencioso.

## Progresso e cancelamento

Parâmetros internos: `/MFSTATUS=<jsonl>`, `/MFCANCEL=<arquivo>`,
`/MFSESSION=<uuid>`, `/DIR=<pasta>`, `/LOG=<arquivo>`. O diário é UTF-8 e contém
uma linha JSON completa por evento, esquema `1`, sessão e sequência. Os eventos
são `state`, `progress`, `completed`, `cancelled`, `blocked` e `error`.

`CurInstallProgressChanged` fornece o numerador/denominador real das unidades de
trabalho do Inno; esses números não são apresentados como contagem de bytes. Callbacks
`BeforeInstall` de arquivos/atalhos/INI e `CurStepChanged` identificam operações.
O frontend não calcula progresso por tempo. Arquivo parcial, sessão diferente,
linhas inválidas ou erro de leitura não encerram a espera pelo processo nativo.

O pedido de cancelamento é um arquivo publicado atomicamente. Antes da instalação
o guard nativo interrompe sem copiar o aplicativo. Durante a cópia, o mecanismo
termina sua transação **oculto** e a interface informa que aguarda a operação
atual antes de reverter. Não se usa `terminate`, `kill` ou `Abort` dentro de
cópia/progresso. `Abort` só cobre a corrida anterior à instalação em `ssInstall`.

O código oficial do Inno 6.7.4 explica por que o botão nativo não atende esse
backend: `TMainForm.Close` exige um wizard visível e um Cancel que possa receber
foco. `WM_CLOSE`, `BM_CLICK` e a chamada de `OnClick` acabam nessa mesma condição;
expor a janela nativa contrariaria o frontend próprio. O controller portanto faz
um rollback compensatório: valida AppId, InstallLocation, manifesto e o comando
da única entrada HKCU autorizada; executa o desinstalador desse pacote com
`/VERYSILENT /SUPPRESSMSGBOXES /NORESTART` fora da pasta do aplicativo; aguarda
o processo e a exclusão final de arquivos/registro pelo helper; só então restaura
o snapshot anterior. Isso remove inclusive arquivos novos que a versão anterior
não continha. Em instalação fresh, restaura o baseline dos atalhos/registro.
Dados pessoais, músicas e arquivos não pertencentes ao pacote permanecem.

Eventos nativos `completed` são capturados internamente e convertidos para fase
`cancelling` quando existe cancelamento solicitado. O frontend recebe
`rolling-back`, `restoring` e, somente após a verificação, `cancelled`.
O código de instalação pode ser zero com `cancelled=True`: a cópia terminou
normalmente e o desinstalador compensatório terminou com zero; os códigos e a
confirmação de restauração ficam em `rollback.json` e `rollback-uninstall.log`.
Falha na remoção/restauração retorna erro, preserva o backup e nunca afirma que
o cancelamento completo ocorreu.
Uma instalação fresh que terminou nativamente mas falhou na confirmação de
versão/manifesto mantém sua entrada de desinstalação para diagnóstico/remoção;
não substitui esse registro pelo baseline vazio enquanto os arquivos existem.
Não existe guard `NextButtonClick` que retorne falso por cancelamento: isso pode
prender a navegação silenciosa e expor um wizard nativo. Pedido já presente na
inicialização recebe ack e `InitializeSetup=False`; pedido na preparação segue
até o `Abort` documentado em `ssInstall`, antes de criar aplicativo/Documentos.
`DisableFinishedPage=yes` também impede exibir a etapa final nativa.

Inno não fornece um backup geral dos arquivos substituídos de uma versão antiga.
Por isso cada instalação grava `musicfull-owned-files.txt`. Antes de atualizar,
o controller copia somente esses arquivos, os dois metadados, o par de arquivos
de desinstalação e os atalhos exatos, além da chave HKCU deste AppId. Verifica
SHA-256 e grava o checkpoint durável antes de passar `/MFUPGRADEBACKUP=<ready.ini>`.
O engine recusa atualização sem esse checkpoint. A fase `backing-up` é cancelável
e não altera o aplicativo; a fase `restoring` não aceita interrupção.

Depois de falha/cancelamento e saída nativa, os bytes anteriores, atalhos e chave
são restaurados. Arquivos não pertencentes ao pacote ficam fora do snapshot.
Itens já idênticos são preservados sem reescrita. Backup corrompido ou restauração
bloqueada produz erro com o local de recuperação; o backup continua disponível.
Após sucesso confirmado, remove-se apenas a árvore exclusiva desse backup,
mantendo os logs. Não há garantia de recuperação automática depois de desligamento
do Windows, encerramento forçado ou corrupção de disco; os checkpoints permitem
diagnóstico/recuperação. A espera por Inno/rollback é cooperativa, sem prazo forçado.

## Compilação e QA

Inno Setup 6.6+; compilação local validada com ISCC 6.7.4:

```powershell
.tools\InnoSetup\ISCC.exe /DPayloadDir="CAMINHO_ABSOLUTO_ONEDIR" /DEngineOutputDir="CAMINHO_DE_SAIDA" /DEngineBaseName=setup-engine installer\engine\musicfull.iss
```

`APP_SOURCE` é alias de `PayloadDir`. O payload precisa conter `MusicFullBot.exe`
e `_internal`, sem sessões/perfis pessoais. A versão definida no script deve
permanecer alinhada com `protocol.APP_VERSION`.

`/DQA_MODE` cria outro AppId
`{C14CC9B5-86B8-4357-9CE0-E3F0610A73DC}`, outro mutex e exige `/MFQAROOT`.
Usar `QaOptions(root)` no controller. Destino, atalhos (`shortcuts\start-menu`,
`shortcuts\desktop`) e logs ficam abaixo desse root; a entrada HKCU é exclusiva
de QA. Não executar o engine de produção para testes de instalação/desinstalação.

Verificações desta frente: 45 testes com arquivos temporários/processos simulados,
compileall, compilação nativa production/QA com fixture e compilação QA com payload
real. A prova nativa explícita `tests/check_installer_native.py` executou três
cenários reais com AppId QA e payload fictício de 32 MiB: fresh cancelado durante
cópia a 11%, fresh completo e upgrade cancelado a 11%. Os dois pedidos ocorreram
com o processo instalador vivo. Foram verificados bytes anteriores, registro,
atalhos, remoção de arquivo novo e preservação de músicas não pertencentes ao
pacote. A limpeza final utilizou o desinstalador anterior restaurado e deixou o
AppId QA e os processos controlados ausentes. Relatório em
`.test-data/installer-native-compensation-001/report.json`.

O atraso de fixture de 15 ms/arquivo existe apenas com **ambas** as defines
`QA_MODE` e `QA_FILE_DELAY_MS`; as compilações de produção e QA com o payload real
não usam essa define. A instalação do produto e a integração Windows completa
são validadas separadamente por `tools/check_installer.py`. Não houve instalação
de produção, acesso a documentos reais, execução do dummy EXE ou geração musical.

O segundo run `.test-data/installer-native-compensation-002/report.json` também
prova cancelamento durante a preparação com o processo vivo: retorno cancelado
com código nativo 3, antes de criar destino, Documentos ou registro QA. O atraso
de preparação de 200 ms depende de `QA_MODE` + `QA_PREPARE_DELAY_MS`, nunca das
compilações reais de produção/QA. Esse run contém quatro cenários registrados.

`setup-engine-qa-previous.exe`, compilado com `/DProductVersion=2.9.9`, é apenas
uma fixture de atualização: usa o payload atual 3.0.0 com outra versão de pacote,
sem representar uma release histórica. O controller 3.0.0 deve rejeitar sua
conclusão como versão final; o harness verifica `ssDone`, exit zero e o marcador
2.9.9 antes de testar o upgrade para 3.0.0.

## Referências oficiais

- [Eventos e progresso](https://jrsoftware.org/inno-setup/documentation/topic_scriptevents.htm).
- [BeforeInstall/AfterInstall](https://jrsoftware.org/inno-setup/documentation/topic_scriptinstall.htm).
- [Parâmetros silenciosos e flags de fechamento](https://jrsoftware.org/inno-setup/documentation/topic_setupcmdline.htm).
- [AppMutex](https://jrsoftware.org/inno-setup/documentation/topic_setup_appmutex.htm), [CloseApplications](https://jrsoftware.org/ishelp/topic_setup_closeapplications.htm).
- [Classes/TNotifyEvent/OnClick](https://jrsoftware.org/inno-setup/documentation/topic_scriptclasses.htm) e [Abort](https://jrsoftware.org/inno-setup/documentation/topic_isxfunc_abort.htm).
- [Dirs/uninsneveruninstall](https://jrsoftware.org/inno-setup/documentation/topic_dirssection.htm).
- [Fonte oficial 6.7.4: Close exige wizard visível](https://github.com/jrsoftware/issrc/blob/is-6_7_4/Projects/Src/Setup.MainForm.pas#L421-L451).
- [Fonte oficial 6.7.4: CancelButton chama Close](https://github.com/jrsoftware/issrc/blob/is-6_7_4/Projects/Src/Setup.WizardForm.pas#L2691-L2712).
- [Fonte oficial 6.7.4: fases do desinstalador e exclusão final do EXE](https://github.com/jrsoftware/issrc/blob/is-6_7_4/Projects/Src/Setup.Uninstall.pas#L192-L276).
- [CurrentFilename](https://jrsoftware.org/inno-setup/documentation/topic_isxfunc_currentfilename.htm) retorna destino que ainda pode conter constantes; o engine chama `ExpandConstant` antes de registrar a propriedade. O percentual usa `MulDiv` com os numeradores nativos, preservando valores intermediários.
- [Ordem e ponto de commit](https://jrsoftware.org/inno-setup/documentation/topic_installorder.htm).
- [FAQ: backup e cancelamento](https://jrsoftware.org/inno-setup/faq).
- [Reutilização do uninstall log](https://jrsoftware.org/inno-setup/documentation/topic_appendnotes.htm).
