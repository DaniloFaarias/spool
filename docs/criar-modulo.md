# Criar um módulo de cliente

Cada cliente é uma pasta em `modulos/<id>/`. O `id` usa só letras minúsculas, números e `_`. O Spool encontra a pasta sozinho na próxima vez que abrir.

```
modulos/zeus/
  modulo.json    quem é o cliente e as regras
  layout.json    a etiqueta padrão
  regras.py      opcional: só para o que a configuração não cobre
```

## 1. `modulo.json`

Copie o de um cliente parecido (`atena` para moda, `hefesto` ou `demeter` para itens, `selene` para volume único) e troque:

```json
{
  "id": "zeus",
  "label": "Zeus Distribuidora",
  "grupo": "Distribuidor",
  "sub": "Expedição · ZPL",
  "icon": "ZE",
  "accent": "#2f6fdf",
  "version": "1.0.0",
  "clientes_banco": ["ZEUS DIST"],
  "recursos": {"impressao": true, "historico": true, "zpl": true, "estoque": true},
  "copias": 1,
  "volumes": {"modo": "itens", "max_por_volume": 30},
  "campos": [
    {"id": "referencia", "rotulo": "Referência", "origem": "REFERENCIA", "amostra": "AP001"},
    {"id": "lote", "rotulo": "Lote", "origem": "LOTE", "amostra": "L2601"}
  ],
  "bloqueios": [{"tipo": "outro_cliente"}, {"tipo": "sem_ean"}],
  "zpl": {"max_cores": 5}
}
```

| Chave | Para que serve |
|---|---|
| `label` e `clientes_banco` | Como o cliente aparece no banco ou na coluna CLIENTE da planilha. O Spool compara o começo do nome (palavra inteira, sem acento) para saber de quem é cada pedido. |
| `copias` | Etiquetas iguais por volume (1 a 20). |
| `volumes.modo` | `grade` (cor × tamanho), `itens` (uma linha por item) ou `unico` (um volume com tudo). |
| `volumes.max_por_volume` | Peças ou unidades por caixa. `0` = sem limite. Vale para o que não estiver na tela **Cadastros**, que define a quantidade por referência e tamanho. |
| `campos` | O que a etiqueta pode mostrar. `origem` é uma coluna da consulta de itens (em maiúsculas) ou uma chave do volume. |
| `bloqueios` | `outro_cliente`, `sem_ean`, `sem_saldo`. Qualquer bloqueio impede imprimir. |

Campos que toda etiqueta já tem: `pedido`, `pedido_cliente`, `cliente`, `vol`, `total_vol`, `volume` ("1/3"), `total`, `referencia_cliente` e `cor_cliente` (tela **Cadastros**; sem cadastro, repetem as suas).

## 2. `layout.json`

O jeito mais fácil: abra o Spool, vá em **Layouts**, escolha o cliente novo, desenhe a etiqueta e salve. O desenho salvo fica na pasta de dados (`<dados>/layouts/<id>.json`). Para torná-lo o padrão do módulo, copie esse arquivo para `modulos/<id>/layout.json`. Sem `spool.toml`, a pasta de dados é `%LOCALAPPDATA%\Spool`.

Se o cliente já tem uma etiqueta em ZPL, cole em **Etiqueta avulsa › Novo modelo** para converter.

## 3. Consultas (se usar banco)

As consultas de `demo/consultas/comum/` listam no cabeçalho quais módulos podem usá-las:

```sql
-- modulos: atena, hefesto, demeter, selene, zeus
```

Acrescente o `id` novo onde ele precisar. Consulta própria do cliente vai em `consultas/<id>/nome.sql` e só ele pode usar.

## 4. `regras.py` (opcional)

Para regras que a configuração não cobre. Cada função é opcional e, se faltar, vale o padrão:

```python
def montar_volumes(itens, meta):
    """Devolve a lista de volumes no formato de docs/arquitetura.md."""

def campos_etiqueta(volume, pedido):
    """Devolve campos extras ou alterados; eles se juntam aos padrão."""
    return {"obs": "FRÁGIL" if volume["total"] > 40 else ""}

def conferir(pedido):
    """Devolve bloqueios extras (lista de textos). Lista vazia = tudo certo."""
    return []
```

Na versão completa, o criador de módulos faz tudo isso pela tela, sem editar arquivos.

## Consulta de itens própria (opcional)

Por padrão os itens vêm de `comum/pedido_itens`. Para usar outra consulta, declare no `modulo.json`: `"consultas": {"itens": "comum/minha_consulta"}`. A consulta continua precisando liberar o módulo na linha `-- modulos:`.
