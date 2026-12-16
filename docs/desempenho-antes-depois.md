# Mainuan Linux: relatório de desempenho e memória, antes e depois

Comparação entre a ISO da tag `v2027.1-rc7` (antes) e a ISO gerada por este repositório no
commit `733304b`, o merge do PR #17 (depois). As duas foram instaladas pelo Calamares em VMs
iguais do libvirt (4 GB de RAM, 2 vCPUs, disco de 40 GB, UEFI) e medidas em quatro boots cada,
com a sessão do usuário ociosa:

- memória: soma da PSS de `/proc/PID/smaps_rollup` de todos os processos, 60 s e 300 s depois
  de o plasmashell ficar ativo;
- custo ocioso: trocas de contexto por segundo e CPU ocupada (`/proc/stat`), durante 120 s
  ociosos entre essas duas medições;
- boot: `systemd-analyze` e o tempo até o SDDM e até o plasmashell;
- serviços, timers, pacotes e journal: `systemctl`, `dpkg-query` e `journalctl -p warning`.

O primeiro boot faz trabalho que só acontece uma vez; por isso as tabelas usam a mediana dos
boots 2, 3 e 4.

Entre as duas ISOs há as mudanças da seção 2 e também commits de outros mantenedores (seção 3).
A seção 5 separa o que vem de cada um. A ISO medida tem a Mainuan Store 0.10.0; a 0.10.1 (build
#19) só corrige o clique na notificação e foi verificada à parte.

## 1. Resultado

Com a sessão ociosa, o sistema instalado usa **276,4 MiB a menos de memória** (PSS somada aos
300 s, −20%) e deixa **285,9 MiB a mais disponíveis** para os programas do usuário. As trocas
de contexto por segundo caíram 9%. O tempo de boot ficou igual, dentro da variação entre
boots.

### Métricas (mediana dos boots 2, 3 e 4)

| Métrica | Antes (RC7) | Depois | Diferença |
|---|---:|---:|---:|
| PSS total aos 300 s | 1358,3 MiB | 1081,9 MiB | **−276,4 MiB (−20%)** |
| PSS total aos 60 s | 1432,4 MiB | 1089,6 MiB | −342,8 MiB (−24%) |
| Memória usada aos 300 s | 1433,3 MiB | 1147,4 MiB | −285,9 MiB |
| Memória disponível aos 300 s | 2410,2 MiB | 2696,1 MiB | +285,9 MiB |
| Processos aos 300 s | 85 | 78 | −7 |
| Trocas de contexto por segundo, ociosa | 127 | 116 | −9% |
| CPU ocupada, ociosa | 0,20% | 0,20% | igual |
| `systemd-analyze` (kernel + userspace) | 5,894 s | 5,940 s | igual |
| Até o SDDM | 5,76 s | 5,72 s | igual |
| Até o plasmashell | 8,96 s | 7,92 s | dentro da variação |
| Firmware até o kernel | 10,06 s | 6,88 s | −3,2 s (menu do GRUB oculto) |
| Serviços de sistema rodando | 27 | 25 | −2 |
| Serviços de usuário rodando | 33 | 28 | −5 |
| Timers do sistema | 20 | 14 | −6 |
| Pacotes instalados | 2352 | 2291 | −61 |
| Tamanho instalado dos pacotes | 7238 MiB | 7132 MiB | −106 MiB |
| Unidades com falha | 0 | 0 | igual |
| Erros no journal | 2 | 2 | igual (os mesmos dois) |
| Avisos no journal | 53 | 41 | −12 |

Variação entre os boots 2 a 4: `systemd-analyze` de 5,75 a 6,23 s no antes e de 5,83 a 6,10 s
no depois; plasmashell de 7,67 a 9,32 s no antes e de 7,72 a 8,01 s no depois.

PSS é a memória de cada processo com as páginas compartilhadas divididas entre quem as usa;
somar RSS contaria a mesma biblioteca várias vezes.

### Onde a memória caiu (PSS por processo aos 300 s, boot 2)

| Processo | Diferença | Causa |
|---|---:|---|
| mainuan-welcome | −155,0 MiB | welcome 1.2.0: abre sozinho só no primeiro login |
| system-upgrade | −41,9 MiB | o system-upgrade do alerta-atualizacao, residente na RC7, foi trocado pela Mainuan Store (outro mantenedor); a bandeja da loja só existe com atualizações pendentes (store 0.10.0) |
| calindac | −38,9 MiB | calindori saiu da ISO |
| kwin_wayland | −28,6 MiB | provavelmente a janela do Welcome, que deixou de abrir (inferência) |
| networkd-dispatcher | −21,5 MiB | removido (o Mainuan usa NetworkManager) |
| kclockd | −7,3 MiB | kclock saiu da ISO |
| packagekitd | −7,1 MiB | sem causa confirmada; provavelmente o system-upgrade, que consultava o PackageKit (inferência) |
| rsyslogd | −2,3 MiB | removido (o journal guarda os logs) |

Essas quedas somam 302,6 MiB. O plasmashell, o kded6 e outros subiram de 1,5 a 3,7 MiB cada, o
que leva ao total de −276,4 MiB. É redistribuição da PSS: com menos processos dividindo as
mesmas bibliotecas, cada um fica com uma parte maior delas.

## 2. O que este trabalho mudou

| Repositório | PR | Versão publicada | Mudança |
|---|---|---|---|
| mainuan-store | #1 | v0.10.0 | A bandeja passa a ser iniciada por um timer de usuário do systemd, de 5 a 10 min após o login e depois 3 h após a verificação anterior. Sem atualizações, termina logo; com atualizações, mostra ícone e notificação até tudo ser instalado. A verificação em segundo plano usa as listas do APT do sistema em vez de rodar `apt-get update` na pasta do usuário. |
| mainuan-store | #2 | v0.10.1 | Corrige o clique na notificação de atualizações, que não abria a loja (ver seção 4). |
| welcome | #10 | v1.2.0 | O autostart passa `--autostart` e o Welcome abre sozinho só no primeiro login. |
| atualizador-de-recursos | #10 | v0.5.0 | A verificação de anúncios passa a ser um timer de usuário que roda uma vez, de 10 a 20 min após o login, em vez de um processo residente. |
| plasma-themes | #9 | v2026.12.13 | Chaac Weather: uma única fonte de dados e novas tentativas espaçadas quando a rede falha. |
| dot-files | #22 | v2026.12.13 | GRUB com o quick boot do Ubuntu (menu oculto, aparece com Shift ou Esc); bandeja do sistema sem o widget de clima do KDE duplicado e sem as entradas do Kup e do KClock; `baloofilerc` com só a indexação por nome (ver seção 5). |
| dot-files | #23, #24 | (próxima versão) | Recommends com o nome novo do painel de controle; sai o `baloofilerc`, que não tinha efeito. |
| build | #16 | (ISO) | Remove os pacotes e arquivos abaixo, fixa as novas versões dos apps e temas, e acrescenta um teste da ISO para cada remoção. Os pacotes da lista de remoção ficam com Pin-Priority −1 durante o build, e o build falha se algum voltar por Recommends. |
| build | #17 | (ISO) | A instalação volta a funcionar sem o rsyslog (ver seção 4). |
| build | #18 | (ISO) | Tira o teste do `baloofilerc` removido. |
| build | #19 | (ISO) | Fixa a loja 0.10.1. |

### Pacotes e arquivos removidos (build #16)

- **Apps:** kamoso, kclock, calindori, kup-backup.
- **Serviços sem uso no Mainuan:** networkd-dispatcher (o Mainuan usa NetworkManager), rsyslog
  (o journal já guarda os logs), sysstat (3 timers), whoopsie (relatório de falhas da
  Canonical), xapp-sn-watcher.
- **Interface de upgrade da Kubuntu:** ubuntu-release-upgrader-qt e
  plasma-distro-release-notifier; e pyqt6-dev-tools, que a RC7 instalava explicitamente em
  `install-apt-packages.lst`.
- **Unidades:** `filter-chain.service` (uma instância ociosa do PipeWire sem filtro
  configurado) e `cloud-init-network.service` (sobra do LiveCD; o cloud-init não está
  instalado).

### Mascarados, sem remover o pacote

`ua-timer` (status do Ubuntu Pro a cada 6 h) e `motd-news` (notícias para o banner do
console). A RC7 listava ubuntu-pro-client, ubuntu-release-upgrader-core e
ubuntu-drivers-common para remoção, mas eles voltavam por dependência. Saíram da lista e
ficam instalados:

- ubuntu-pro-client: exigido pelo ubuntu-minimal e pelo update-manager-core;
- ubuntu-release-upgrader-core: exigido pelo update-manager-core, que vem pela cadeia
  ttf-mscorefonts-installer → update-notifier-common → update-manager-core;
- ubuntu-drivers-common: exigido pelo mainuan-gestao-drivers.

### O que foi mantido de propósito

Firmware, cabeçalhos do kernel, fwupd (e o `fwupd-refresh`), `apt-daily`, KDE Connect e
acessibilidade (Orca, kaccess) continuam como estavam. Removê-los economizaria memória ou
disco, mas quem vem do Windows perderia atualização de firmware, drivers, integração com o
celular ou acessibilidade.

## 3. Mudanças de outros mantenedores no mesmo intervalo

Commits entre `v2027.1-rc7` e `f714762`, o último antes deste trabalho, que também entram na
comparação:

- `87c57c4`, `60ce9da`, `b492f6b`: a Mainuan Store entra na ISO e o system-upgrade do
  alerta-atualizacao sai.
- `abd986f`, `88dc763`, `16413fa`: remoção do Discover.
- `50b21c1`: remoção do Jitsi Meet em flatpak e dos seus runtimes.
- `1d9d9bc`, `10f3520`, `48437f0`, `cbd63a6`: welcome 1.1.3, dot-files 2026.11.27 e
  2026.11.28, e o painel de controle renomeado para mainuan-painel-de-controle.
- `f714762`: inclui o ripgrep.
- Ajustes do próprio build (montagem do chroot, downloads, GRUB do host) que não mudam o
  sistema instalado.

Por isso a diferença de pacotes (−61) e de tamanho instalado (−106 MiB) mistura este trabalho
com esses commits.

## 4. Defeitos encontrados e corrigidos no caminho

- **Instalação quebrada sem o rsyslog.** O `calamares-logs-helper` do Kubuntu roda `set -e` e
  copia `/var/log/syslog`; sem o rsyslog esse arquivo não existe e o instalador falhava no
  fim. O CI não testa instalação, então o problema só apareceu na VM. Agora o build troca a
  cópia por `journalctl --boot`, e um teste da ISO confere a troca (build #17). A reinstalação
  chegou ao "Tudo pronto", com o syslog em `/var/log/installer`.
- **O instalador aceitava senha vazia** (presente desde antes deste trabalho). Deixar a senha
  em branco mostrava só um aviso, e o sistema instalado ficava com um usuário do grupo `sudo`
  sem senha; o hash gravado foi conferido numa VM. Um patch do Ubuntu no Calamares só aplica
  as regras do `users.conf` quando `allowWeakPasswordsDefault` é `true`, e o Kubuntu traz
  `false`; o modo OEM e o assistente do primeiro boot nem definem a chave. O build #21 (em
  revisão) liga a chave nos três e faz o CI instalar a ISO pelo Calamares, conferindo que senha
  vazia desabilita o Avançar.
- **Clique na notificação de atualizações não abria a loja** (presente desde antes deste
  trabalho). O Plasma só entrega o clique à conexão D-Bus que criou a notificação, e quem a
  criava era um `gdbus` que já tinha saído. O QtDBus não serve para isso: não envia `uint32`, e
  o Plasma recusa a chamada. A bandeja agora cria e escuta a notificação pela mesma conexão
  (`python3-dbus`, que a imagem já trazia pelo Orca). Na VM, o clique abriu a loja na página
  Atualizações, num scope próprio do systemd. **Parar avisos de atualizações** e desligar o
  aviso nas Configurações agora também fecham a notificação, que antes ficava na tela com um
  clique sem efeito.
- **`create-symlinks` do build apagava o alvo do link ao rodar de novo.** O `readlink -m`
  seguia o link já criado; num build repetido, isso podia apagar o `/dev/null` do host pelo
  bind mount. Agora só a pasta é resolvida (build #16).
- **Testes da ISO que nunca tinham rodado num build:** a fonte do tema do GRUB (o grep não
  aceitava a indentação com TAB) e a espera pelo plasmashell no teste da sessão live com
  Secure Boot (build #16).
- **Nome antigo do painel de controle** nos testes e no Recommends do dot-files (build #16,
  dot-files #23).

## 5. Limites da comparação

- **Disco:** o espaço usado caiu de 10959 para 8381 MiB, mas a maior parte disso veio do
  Jitsi Meet e de cerca de 2 GB de runtimes flatpak que saíram no commit `50b21c1`, de outro
  mantenedor.
- **Baloo:** o dot-files #22 limitou o Baloo à indexação por nome, mas isso não economizou
  nada, porque o Baloo já vinha desligado. O Ubuntu aplica
  `Disable-the-file-indexer-by-default.patch` no pacote. Por isso o `baloofilerc` foi removido
  depois (dot-files #24, build #18).
- **Kernel:** o antes foi medido com o kernel 7.0.0-43 e o depois com o 7.0.0-48. O kernel
  entra nas duas medições e pode explicar parte das pequenas diferenças de CPU e de boot; não
  explica a queda de PSS, que está nos processos listados acima.
- **Boot:** igual. Os −3,2 s do firmware até o kernel são o menu do GRUB que deixou de
  aparecer, não um boot mais rápido.
- **Primeiro boot:** o `systemd-analyze` do primeiro boot do depois deu 37,7 s. As unidades
  mais lentas no `systemd-analyze blame` foram plymouth-start (16 s), grub2-common (13 s) e
  gpu-manager (12 s), que rodam em paralelo. Não há medição do primeiro boot do antes para
  comparar.

## 6. Verificado na VM

- O Welcome abre no boot 1 e não abre nos boots 2 a 4.
- `ua-timer` e `motd-news` estão mascarados.
- O Chaac Weather mostra a temperatura no painel instalado e na sessão live.
- Sem atualizações, a verificação da loja usa 643 ms de CPU em 1,46 s e termina; nada fica
  residente.
- Com uma atualização pendente (um pacote rebaixado de propósito), a bandeja fica residente
  com o número 1 no ícone, usando de 66 a 75 MiB de PSS, e o clique na notificação abre a
  loja (0.10.1).
- A verificação de recursos rodou uma vez, cerca de 14 min após o login, com 13 MiB de PSS
  enquanto rodava.
- O tema do GRUB aparece na sessão live; no sistema instalado o menu fica oculto.
- O CI do build passou nos testes da sessão live em UEFI, UEFI com Secure Boot e BIOS.

## 7. O que fica para decidir

- **Atualizações de segurança dependem da loja.** A RC7 já vinha sem unattended-upgrades e
  sem apport. O usuário só recebe atualizações quando a bandeja da loja avisa e ele aceita.
  Para quem vem do Windows, que instala atualizações sozinho, isso é uma diferença que vale
  explicar ou mudar.
- **O CI não testava a instalação.** Foi assim que a quebra do rsyslog passou. O build #21 (em
  revisão) instala a ISO pelo Calamares numa VM e confere o disco instalado; o boot do sistema
  instalado ainda não é testado.
- **Senhas fracas passam a ser recusadas** com o build #21, como o `users.conf` do Kubuntu já
  declarava (por exemplo `12345678` e `maria1234`). Para quem vem do Windows é uma mudança
  visível. O Calamares só oferece liberar senhas fracas por uma caixa de escolha, e ela libera
  também a senha vazia.
- **A loja aberta verificava o tema a cada 3 s, o idioma a cada 5 s e a cor de destaque a cada
  15 s.** O mainuan-store #3 (0.10.2, em revisão) passa a seguir o tema e a cor por sinais de
  mudança e tira a consulta do idioma, que vem do ambiente da sessão e não mudava com ela.
- **zram e systemd-oomd** não foram ligados: a medição não mostrou pressão de memória em
  4 GB com a sessão ociosa.
- **Os avisos que restam no journal** são do upstream ou da VM (locale C em helpers do KDE,
  spice, mesa, amd_pstate e wireplumber).
- **O QML da loja registrava um aviso** para cada app sem ícone no tema (por exemplo o 0 A.D.).
  O mainuan-store #3 deixa de pedir esses ícones.
