# Arquitetura do Spool

Contrato entre as partes do programa. Quem mudar uma interface descrita aqui atualiza este arquivo.

## Visão geral

```
spool/
  app.py              janela (pywebview) e hub_call: a única função exposta à interface
  config.py           caminhos e opções (spool.toml ou padrão), sem nada fixo no código
  zpl/
    motor.py          layout + campos + volume → texto ZPL
    importar.py       ZPL colado → layout editável
  modelos.py          modelos de etiqueta avulsos (Novo modelo, Etiqueta avulsa)
  seguranca.py        validação das consultas e montagem de parâmetros (só leitura)
  banco/
    __init__.py       Banco: carrega as consultas, controla a permissão por módulo, chama o driver
    sqlite.py         driver SQLite (o único da versão aberta)
    nenhum.py         sem banco: `[banco] tipo = "nenhum"`, só planilha (consultar levanta `SemBanco`)
  impressora.py       destinos: arquivo .zpl, rede (TCP 9100) e Windows (RAW)
  planilha.py         planilha CSV/XLSX → linhas no formato de comum/pedido_itens
  pdf.py              romaneio em PDF (reportlab) ou HTML pronto para imprimir
  nucleo/
    modulos.py        descobre e carrega os módulos (pasta modulos/)
    layout.py         layout de cada módulo: carregar, salvar, restaurar, validar
    historico.py      histórico por pedido, com versões e eventos
    expedicao.py      buscar pedidos → montar volumes → conferir → imprimir → registrar
  ui/
    index.html        interface inteira
modulos/<id>/         um cliente por pasta (configuração, não código)
demo/                 banco SQLite e consultas de demonstração
tests/                unittest, só biblioteca padrão
```

Regras para todo o código:
- Python 3.11+. O núcleo usa só a biblioteca padrão. Dependências externas são opcionais e importadas dentro da função que as usa: `pywebview` (janela), `pywin32` (impressora Windows), `openpyxl` (Excel), `reportlab` (PDF). Sem elas, o resto funciona e os testes passam.
- Nomes, comentários e mensagens em português.
- Nenhum caminho fixo. Tudo vem de `config.py`.
- Nada de dados ou nomes de operações reais: nome de empresa, cliente, servidor, caminho ou logo.

## Formatos compartilhados

### Volume (entra no motor ZPL e no histórico)
```python
{
  "vol": 1, "total_vol": 3,
  "pedido": "100001",
  "grade": [                                  # moda: uma linha por cor; outros setores: uma por item
    {"cor": "PRETO", "fim": "", "tams": {"P": 6, "M": 6}, "tt": 12}
  ],
  "total": 12,
  "extra": {"caixa": "CX-M", "peso_kg": 2.4}   # livre; "tamanhos" aqui sobrepõe os do pedido
}
```

### Pedido processado
```python
{
  "pedido": "100001", "pedido_cliente": "AT-2026-0001", "cliente": "Atena Têxtil",
  "modulo": "atena",
  "tamanhos": ["P", "M", "G", "GG"],          # colunas da grade; vazio fora de moda
  "volumes": [ <volume>, ... ],
  "itens": [ {linha da consulta comum/pedido_itens}, ... ],
  "bloqueios": ["texto", ...],                # não vazio = não imprime
  "avisos": ["texto", ...]
}
```

### Layout de etiqueta (versão 3, o mesmo formato do editor de layout)
```python
{"versao": 3, "largura": 800, "altura": 560,
 "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0},
 "elementos": [ {"id", "tipo": "texto"|"barcode"|"qrcode"|"caixa"|"linha"|"circulo"|"imagem"|"tabela", "x", "y", ...} ]}
```
- `id` e `grupo` de elemento: `[A-Za-z0-9_-]{1,40}`. `id` inválido vira `e<n>` (n = posição); repetido ganha sufixo `_2`, `_3`… sem passar de 40; `grupo` inválido sai. A interface usa esses valores em atributos `data-*`, nunca em código.
- `linha`: `{"w": comprimento, "esp", "orient": "H"|"V"}`.
- `cond` (opcional): o elemento só sai quando a condição vale; o motor conhece `"lacre"` (campo `obs`, opção `cond_lacre`).
- Validador único: `spool.nucleo.layout.validar_layout(layout, campos_ok=None, simbologias=...)`. `spool.modelos.validar_layout` usa o mesmo.

## Interfaces

### `spool.zpl.motor`
- `MOTOR_API: int`, `MOTOR_VERSAO: str`
- `SIMBOLOGIAS: dict[str, {"nome": str, "dados": fn(valor)->str, "zpl": fn(altura, legenda, opcoes)->str}]`
- `simbologias() -> dict[str, str]` (id → nome, para o editor)
- `zpl_etiqueta(layout, campos: dict, volume: dict | None = None, tamanhos: list | None = None, opcoes: dict | None = None) -> str` (sempre `^XA … ^XZ`; erro de layout → `ValueError`)
- `zpl_txt(valor) -> str` (texto seguro para ZPL)
- Também públicos: `OPCOES_PADRAO`, `TIPOS`, `PADROES`, `dados_barcode`, `redimensionar_bitmap`. EAN-13 com 13 dígitos confere o verificador.

### `spool.zpl.importar`
- `importar(texto_zpl: str) -> {"ok": bool, "layout": dict, "campos": list, "avisos": list, "ignorados": list, "variaveis": list}`; falha → `{"ok": False, "erro"}`
- Imagem (`~DG`, `^GF`) com tamanho declarado acima de `MAX_LADO`×`MAX_LADO` pontos (2000×2000, `MAX_BITMAP` = 500 000 bytes) é ignorada com aviso, sem alocar; `:Z64:` descomprime no máximo o tamanho declarado.

### `spool.modelos`
- `ModelosHub(pasta: Path, enviar: Callable[[str], str] | None)` com `listar()`, `chamar(mid, funcao, payload)`, `teste(mid, layout=None)`, `importar_zpl(texto)`, `criar(nome, origem, base="", zpl="", campos=None, mapa=None)`, `imprimir(mid, linhas, copias=1)`. Funções de `chamar`: `carregar_layout`, `salvar_layout`, `restaurar_layout`, `avulsa_info`, `avulsa_imprimir`, `avulsa_arquivo` (exige `caminho`), `avulsa_teste`, `excluir_modelo`. Histórico em `<dados>/modelos/historico/<id>.json`

### `spool.seguranca`
- `ler_consulta(nome: str, texto: str) -> {"nome", "texto", "sql", "modulos": list, "timeout": int}`; erro → `ValueError`
- `montar_sql(sql: str, params) -> (sql_final, binds)`; `?` = um valor, `?*` = lista (cada item vira `CAST(? AS VARCHAR(100))`), no máximo 2000 valores; timeout de 1 a 120 s

### `spool.banco`
- `Banco(pasta_consultas: Path, driver)`; `driver = SQLiteDriver(arquivo)` (abre só leitura: `file:...?mode=ro`)
- `Banco.nomes() -> list[str]` (`"comum/pedido_itens"`, `"hub/cliente_pedido"`, ...)
- `Banco.pode(modulo, nome) -> bool`: pasta do próprio módulo, `comum/` com o módulo em `-- modulos:`; `hub/` só para `modulo="@hub"`
- `Banco.consultar(modulo, nome, params=()) -> {"colunas": list[str], "linhas": list[tuple]}`; sem permissão → `PermissionError`
- `Banco.para_modulo(modulo) -> fn(nome, *params)` (a única coisa que um módulo recebe)
- `linhas_dict(resultado) -> list[dict]`; `Banco.recarregar()`; constante `NUCLEO = "@hub"`. Módulo que começa com `@` ou se chama `hub` não recebe consultas.
- Driver: `Protocol` com `executar(sql, binds, timeout) -> (colunas, linhas)`. O SQLite tem quatro travas: `mode=ro`, `query_only`, autorizador só de leitura e `ATTACH` desligado.
- Erros de `consultar`: `PermissionError`, `ValueError` (parâmetros), `FileNotFoundError`, `TimeoutError`, `sqlite3.DatabaseError`.

### `spool.impressora`
- `criar(config: dict) -> Impressora`; config `{"tipo": "arquivo", "pasta": "..."}` | `{"tipo": "rede", "host": "...", "porta": 9100}` | `{"tipo": "windows", "nome": "..."}`
- `Impressora.enviar(zpl: str | bytes) -> str` (texto vai em UTF-8; devolve a descrição do destino); `Impressora.nome`: `arquivo:<pasta>`, `host:porta` ou o nome da fila do Windows. O destino `arquivo` nunca sobrescreve.

### `spool.planilha`
- `ler_com_avisos(caminho) -> (linhas, avisos)`: o mesmo que `ler`, mais os avisos da leitura (`"Linha N: QUANTIDADE '1.200' lida como 1200 (ponto como separador de milhar); confira."`). O app usa esta e junta os avisos, com o prefixo `Planilha:`, em `avisos` do pedido processado (e em `avisos_planilha` da resposta).
- `ler(caminho) -> list[dict]` (avisos da última chamada em `planilha.ultimos_avisos`; não é seguro entre threads, prefira `ler_com_avisos`) com as colunas de `comum/pedido_itens` em maiúsculas (cabeçalhos tolerantes, com sinônimos); opcionais `LOTE` e `VALIDADE`. Até 5000 linhas e 20 MB.
- Erros: `ValueError` ("Linha N: ..."), `RuntimeError` (Excel sem openpyxl), `FileNotFoundError`.
- `ler_pedidos(caminho) -> [{"pedido", "linhas", "avisos"}]`: separa a planilha por pedido. Linha sem número só vale se a planilha tiver um pedido só.
- `modelo_csv(caminho) -> Path` grava uma planilha de exemplo.

### `spool.pdf`
- `romaneio(pedido_processado, pasta, empresa="") -> Path`: `.pdf` com reportlab, senão `.html` para imprimir; nunca sobrescreve. O chamador passa `<dados>/saida/`.
- `tem_reportlab() -> bool`

### `spool.nucleo`
- `modulos.Modulos(pasta: Path)` com `listar()`, `obter(id)`, `erros`, `recarregar(mid=None)`, `modulos_do_cliente(cliente)`, `modulo_do_cliente(cliente)`; função `norm_cli`. O prefixo do cliente casa por palavra inteira
- `Modulo`: `id`, `meta`, `pasta`, `regras` (ou `None`), `gancho(nome)`, `bloqueia(tipo)`
- `layout.Layouts(pasta_dados, modulos=None, simbologias=...)` com `carregar`, `salvar`, `restaurar` (move o editado para `.bak.json`), `desfazer`, `padrao`, `editado`, `validar(layout, campos_ok=None)`
- `historico.Historico(pasta_dados)` com `registrar(mid, origem, pedido, volumes=None, versao=None) -> {versao, nova}`, `listar(mid)`, `carregar(mid, pedido)`, `apagar_versao`, `apagar_pedido` (não achou → `LookupError`), `buscar(termo)` (mín. 3 letras/números, senão `ValueError`; procura pelo número interno), `Historico.versao(doc, id=None)`. `carregar` levanta `LookupError` (não achou) ou `ValueError` (principal e `.bak` ilegíveis).
  Nome do arquivo: `historico.nome_arquivo(pedido)` = parte legível + `-` + 8 caracteres do sha1 do pedido + `.json.gz`; nunca monte o caminho na mão.
  Arquivo: `{"formato": 1, "modulo", "pedido", "pedido_cliente", "cliente", "versoes": [{"id", "tamanhos", "total_volumes", "total_pecas", "volumes", "eventos": [{"quando", "origem", "posto", "volumes"?}]}]}`. Nova versão só quando os volumes mudam; até 30 versões; `posto` = nome do PC, nunca o usuário.
- `expedicao.Expedicao(banco, modulos, layouts, historico, impressora, motor=None)`:
  - `identificar(pedidos) -> {"ok", "grupos": [{"modulo", "label", "fila"}], "sem_modulo": [{..., "dono"}], "nao_encontrados"}`: de qual cliente é cada pedido, numa consulta só
  - `abrir_planilha(pedidos, arquivo)` (saída de `planilha.ler_pedidos`) → a mesma resposta de `identificar`, mais `planilha: {arquivo, linhas, pedidos}`. O cliente vem da coluna CLIENTE. Enquanto ela estiver aberta (`planilha_aberta()`, `fechar_planilha()`), identificar, buscar e processar procuram nela **antes** do banco; cada item da fila traz `origem` (`planilha` ou `banco`). Fica só na memória. Pedido com dois clientes diferentes sai bloqueado.
  - `buscar(mid, pedidos) -> {"ok", "fila", "fora": [{..., "modulo", "label"}], "nao_encontrados"}`
  - `processar(mid, pedido) -> pedido processado` (com `total_pecas`); `processado(mid)`; `conferir_atual(mid, pedido)` → cópia do processado se for `pedido`, senão `ValueError`
  - `processar_linhas(mid, linhas, pedido=None, pedido_cliente=None, cliente=None) -> pedido processado`: mesmas colunas de `comum/pedido_itens`, vindas de planilha (pacote Essencial, sem ERP). Os parâmetros valem mais que a planilha; mais de um pedido ou nenhum → `ValueError`; `outro_cliente` decide pelo nome do cliente (`modulo_do_cliente`); cliente não reconhecido gera aviso.
  - `imprimir(mid, volumes=None, pedido=None)` (com `pedido` diferente do processado → `{"ok": False, "erro": "O pedido X não é o que está processado (Y). Processe de novo.", "total": 0}`), `reimprimir(mid, pedido, versao=None, volumes=None, copias=1)`, `teste(mid, layout=None)` → `{"ok", "msg", "total"}` ou `{"ok": False, "erro"}`; `teste` devolve também `"zpl"`
  - Cópias seguem juntas por volume (1, 1, 2, 2…) num envio só.
  - Volumes: `grade` = uma referência por volume, até `max_por_volume` peças e `zpl.max_cores` cores; `itens` = acumula até `max_por_volume` unidades; `unico`. `0` = sem limite.
  - Bloqueios: `outro_cliente`, `sem_ean`, `sem_saldo` (item já sem saldo a entregar). Pedido sem nada a expedir é sempre bloqueado. Mais de 10 tamanhos numa referência (`MAX_TAMANHOS`, colunas da tabela do motor) bloqueia: "Tamanhos demais para a etiqueta (máximo 10 por referência): ...". Volumes de moda trazem `extra.tamanhos` só da referência do volume.

### `spool.app` (interface ↔ núcleo)
- `SpoolAPI.hub_call(action, data_json) -> dict`, nunca levanta exceção. Ações que alteram estado (`exp_processar`, `exp_planilha`, `exp_imprimir`, `exp_romaneio`, `hist_reimprimir`, `hist_apagar_*`, `lay_salvar`, `lay_restaurar`, `lay_desfazer`, `mod_chamar`, `mod_criar`) rodam uma de cada vez (`SpoolAPI._lock`).
- `exp_ajustar {mid, pedido, base, itens: {posição: qtd}, motivo}`: remonta o processado sem ir ao banco. Bases: `entregar` (saldo) e `original` (QUANTIDADE). O pedido ganha `ajuste` e `itens_origem`; os bloqueios continuam sobre os itens de origem.
- `exp_volumes {mid, pedido, volumes: [{de, linhas}], motivo}`: troca os volumes do processado (formato em `nucleo/ajustes.editar_volumes`). `hist_editar` faz o mesmo no histórico: exige `motivo`, grava versão nova com evento `edicao` e não imprime. `hist_reimprimir` aceita `motivo`.
- `cad_carregar {mid}`, `cad_salvar {mid, tipo, linha, antes?}`, `cad_excluir {mid, tipo, linha}`, `cad_exigir {mid, tipo, exigir}`, `cad_importar {mid, tipo, caminho}`: cadastros do cliente (`nucleo/cadastros.py`, `<dados>/cadastros/<id>.json`). `tipo`: `caixas` (referência, tamanho opcional, quantidade) ou `cores` (referência e/ou cor → as do cliente). Todas devolvem o cadastro inteiro; importar inclui e atualiza, não apaga, e com erro não grava nada.
  - Caixa: vale a quantidade do tamanho; senão a da referência; senão `max_por_volume`. Tamanhos com quantidades diferentes na mesma caixa somam a fração que ocupam. Não se aplica ao modo `unico` nem a módulo com `montar_volumes`.
  - Cores: a linha da grade guarda `cor_cliente` e `referencia_cliente`, então a reimpressão repete o que saiu. A tabela da etiqueta leva a cor do cliente; tela e romaneio mostram as duas.
  - `exigir`: item sem cadastro bloqueia (padrão das cores) ou só avisa (padrão das caixas). Arquivo ilegível é erro, nunca "sem cadastro".
- Campo de etiqueta que vem de coluna da consulta (lote, validade): se os itens do volume divergem, sai `DIVERSOS` (EAN sai vazio), nunca o valor de um deles.
- `exp_imprimir` e `exp_romaneio` aceitam `pedido`: o número mostrado na tela (a interface sempre manda). Diferente do processado no módulo → `{"ok": False, "erro"}` sem imprimir (duas abas, outro pedido no meio). Sem `pedido`, vale o processado (compatibilidade).
- Erros esperados (`RuntimeError`, `OSError`, `pywintypes.error`) em planilha, impressão, reimpressão, romaneio, teste e `mod_chamar` voltam como mensagem curta, sem traceback; o resto vira "Erro inesperado" e vai para o log.
- Caminhos na tela: só o nome do arquivo (romaneio devolve `arquivo` = nome) ou `caminho_tela(p)`, que troca o começo do perfil por `%LOCALAPPDATA%`, `%APPDATA%` ou `%USERPROFILE%` (`inicio.dados`, `abrir_saida`). A pasta se abre pela ação `abrir_saida` (botão "Abrir pasta de saída").
- Modo navegador (`criar_servidor`): só 127.0.0.1, confere `Host` e `Origin`, exige `application/json`. Token de sessão `srv.token` (`secrets.token_urlsafe(32)`, novo a cada início): a URL aberta é `url_servidor(srv)` = `http://127.0.0.1:<porta>/?t=<token>`; a página guarda o token em `sessionStorage`, tira da barra de endereço e manda em `X-Spool-Token` em todo `POST /api`; sem ele ou errado → 403. Toda resposta leva `X-Frame-Options: DENY` e `Content-Security-Policy` com `frame-ancestors 'none'` (script e estilo `'unsafe-inline'`, imagens `data:`). A janela pywebview chama `hub_call` direto, sem HTTP e sem token.

## Módulo (`modulos/<id>/`)

```
modulo.json    identidade, recursos, campos da etiqueta e regras simples
layout.json    layout padrão da etiqueta (o editado fica na pasta de dados)
regras.py      opcional: funções que sobrepõem o comportamento padrão
```

`modulo.json`:
```json
{
  "id": "atena", "label": "Atena Têxtil", "grupo": "Varejo", "sub": "Expedição · ZPL",
  "icon": "AT", "accent": "#7c5cff", "version": "1.0.0",
  "clientes_banco": ["ATENA"],
  "recursos": {"impressao": true, "historico": true, "zpl": true, "estoque": true},
  "copias": 2,
  "volumes": {"modo": "grade", "max_por_volume": 48},
  "campos": [{"id": "pedido", "rotulo": "Pedido", "origem": "PEDIDO"}],
  "bloqueios": [{"tipo": "outro_cliente"}, {"tipo": "sem_ean"}],
  "zpl": {"max_cores": 5}
}
```

`volumes.modo`: `"grade"` (moda: cor × tamanho), `"itens"` (uma linha por item) ou `"unico"` (um volume com tudo).

Chaves opcionais: `volumes.ordem_tamanhos`; `origem` de campo pode ser coluna opcional (`LOTE`, `VALIDADE`: a consulta de itens traz o lote que vence primeiro); `amostra` em cada campo (etiqueta de teste). Padrões: `grupo` "Clientes", `volumes.modo` "unico", `copias` 1 (1 a 20).

Ganchos opcionais em `regras.py`, todos com o padrão como reserva: `montar_volumes(itens, meta) -> list[volume]`, `campos_etiqueta(volume, pedido) -> dict`, `conferir(pedido) -> list[str]` (bloqueios extras).

## Pasta de dados (fora do repositório)
```
<dados>/layouts/<mid>.json
<dados>/historico/<mid>/<nome_arquivo(pedido)>   (já termina em .json.gz)
<dados>/modelos/<id>.json
<dados>/saida/            (ZPL do destino "arquivo", PDFs)
<dados>/logs/
```

## Extensões (`spool/extensoes.py`)

Se houver um pacote `spool_completa` importável, o Spool o carrega ao iniciar. Sem ele, nada muda.

- `drivers() -> {"tipo": fabrica(banco_cfg, cfg)}`: tipos de banco extras aceitos em `[banco] tipo`.
- `registrar(api, ext)`: `ext.acao(nome, funcao, travada=False)` soma ações ao `hub_call`; `ext.ouvir(f(evento, dados, resultado))` recebe cada ação travada que deu certo (impressão, reimpressão, layout salvo…); `ext.interface(js, css)` soma interface, entregue pela ação `ext_ui` e injetada pela página; `ext.edicao` nomeia a edição.
- Erro ao registrar deixa o programa na versão aberta; erro de um ouvinte vai para o log e não derruba a ação.

## Ajuda na tela

- `AJUDA_TELA[tela ou id da janela] = [[seletor, texto], …]` no `index.html`. Só aparecem as partes visíveis; um observador refaz os balões quando a tela muda. Sem espaço para todos, os textos viram uma lista embaixo.
- `TAREFAS = [[título, tela, [passos]], …]` monta a tela Ajuda. As extensões acrescentam às duas.
- `<dados>/ajuda.json`, com o formato de `AJUDA_TELA`, troca os textos de uma tela sem mexer no programa (ação `ajuda_textos`). Texto novo: curto, dizendo para que serve e o que fazer.
