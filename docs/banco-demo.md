# Banco de demonstração

Arquivo: `demo/spool_demo.sqlite`, gerado por `demo/gerar_demo.py` com semente fixa (o resultado é sempre o mesmo). Data-base dos dados: 2026-12-01.

## Tabelas

| Tabela | Linhas | O que guarda |
|---|---|---|
| `empresa` | 1 | A empresa que expede (Argo Logística) |
| `clientes` | 4 | Destinatários. `codigo` é o id do módulo; `copias_etiqueta`, quantas etiquetas iguais por volume |
| `produtos` | 76 | Catálogo. Moda tem `cor` e `tamanho`; os outros setores têm `controla_lote = 1` |
| `pedidos` | 40 | 10 por cliente. `numero` é o interno; `pedido_cliente`, o número no sistema do cliente. `status`: aberto, separacao, expedido |
| `pedido_itens` | 166 | Itens com `quantidade` e `quantidade_entregue` |
| `estoque` | 94 | Saldo por produto, `lote`, `validade` e `endereco` (rua+prédio-nível) |
| `caixas` | 3 | Caixas padrão com medidas e peso máximo, para montar volumes |

## Consultas

| Consulta | Parâmetros | Devolve |
|---|---|---|
| `hub/cliente_pedido` | `?*` pedidos | qual módulo é dono de cada pedido; o núcleo usa para rotear e para barrar pedido de outro cliente |
| `comum/pedido_itens` | `?*` pedidos | itens prontos para virar volumes e etiquetas |
| `comum/entrega_carteira` | `?*` pedidos | quanto falta entregar por pedido |
| `comum/estoque_referencia` | `?*` referências | saldo total por referência |
| `comum/estoque_lote` | `?*` referências | saldo por lote, validade e endereço (validade mais curta primeiro) |
| `comum/lista_separacao` | `?` pedido | itens na ordem dos endereços, do lote que vence primeiro |

## Exemplos para testar
- Pedidos `100001` a `100010`: Atena Têxtil (moda). `100011` a `100020`: Hefesto. `100021` a `100030`: Deméter. `100031` a `100040`: Selene.
- Referências: `MD001`–`MD005` (moda), `AP001`–`AP006`, `AL001`–`AL005`, `CS001`–`CS005`.
