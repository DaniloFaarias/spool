# Spool

**Expedição sem erro de etiqueta.** O Spool imprime a etiqueta certa de cada cliente direto na impressora térmica (ZPL), monta os volumes a partir do pedido, barra o que está errado antes de sair e guarda o histórico de tudo o que foi impresso.

![Expedição: pedido com volumes, grade de cor e tamanho e conferência](docs/img/expedicao.png)

> Esta é a **versão aberta**, de demonstração. Tudo aqui usa uma empresa e clientes fictícios e roda na hora, sem instalar nada além do Python.

## O problema

Cada cliente pede uma etiqueta diferente: campos, código de barras, quantidade de cópias, grade de tamanhos. Na maioria das expedições isso é feito à mão, em planilha, ou depende de uma pessoa que "sabe fazer a etiqueta do cliente X". Quando sai errado, vira retrabalho, multa ou carga recusada.

## O que o Spool faz

| | |
|---|---|
| **Um módulo por cliente** | Cada cliente tem a sua etiqueta, as suas regras e o seu jeito de montar volumes. Módulo é configuração (`modulo.json` + `layout.json`), não programa. |
| **Volumes automáticos** | Por grade de cor × tamanho (moda), por itens (autopeças, alimentos) ou volume único (e-commerce), com limite de peças por caixa. |
| **Conferência antes de imprimir** | Pedido de outro cliente sai da fila. Item sem código de barras, sem saldo ou pedido vazio bloqueia a impressão. |
| **Impressão direta** | ZPL para Zebra e compatíveis: pela rede (porta 9100), pela fila do Windows ou em arquivo `.zpl` (demonstração). |
| **Histórico e reposição** | Cada impressão fica registrada, com versões. Perdeu uma etiqueta? Reimprima só o volume que falta. |
| **Editor de etiqueta** | Arraste textos, campos, códigos de barras (Code128, Code39, EAN-13, ITF), QR, caixas, linhas, imagens e a tabela de grade. Cole um ZPL que você já usa e ele vira modelo editável. |
| **Estoque** | Saldo por referência e por lote, com validade e endereço. |
| **Planilha ou banco** | Pedidos lidos de CSV/Excel ou do banco de dados, sempre em modo só leitura. |
| **Romaneio** | PDF (ou HTML para imprimir) com volumes, quantidades e campo de conferência. |

**Vídeo de 1 minuto:** [docs/video/spool-demo.mp4](docs/video/spool-demo.mp4). Mostra a busca de pedidos, o bloqueio de pedido de outro cliente, a impressão, a reposição de um volume, o editor e o estoque.

<table>
<tr>
<td><img src="docs/img/inicio.png" alt="Início com os clientes"></td>
<td><img src="docs/img/layouts.png" alt="Editor de etiqueta"></td>
</tr>
<tr>
<td><img src="docs/img/reposicao.png" alt="Reposição pelo histórico"></td>
<td><img src="docs/img/estoque.png" alt="Estoque por lote e validade"></td>
</tr>
</table>

## Rodar a demonstração

Precisa do [Python 3.11](https://www.python.org/downloads/) ou mais novo.

```
git clone <este repositório>
cd Spool
python -m spool
```

Sem a biblioteca de janela, o Spool abre no navegador (só no seu computador, em `127.0.0.1`). As etiquetas da demonstração viram arquivos `.zpl` na pasta de saída; dá para conferir o desenho colando o conteúdo num visualizador de ZPL.

Opcional, para a janela própria, o romaneio em PDF e planilhas Excel:

```
python -m pip install pywebview reportlab openpyxl
```

### Roteiro de 2 minutos
1. **Início:** os quatro clientes da Argo Logística, cada um de um setor.
2. **Expedição › Atena Têxtil:** digite `100001`. O Spool monta os volumes com a grade de cor e tamanho. Clique em **Imprimir**.
3. Digite `100011` ainda na Atena: é um pedido da Hefesto, e ele fica separado como "de outro cliente".
4. **Planilha:** carregue `demo/pedido_exemplo.csv` na Atena.
5. **Reposição:** busque `100001` e reimprima só o volume 2.
6. **Layouts:** arraste um campo, salve e imprima um teste.
7. **Estoque:** busque `AL001` e veja os lotes com validade.

Pedidos da demonstração: `100001`–`100010` Atena Têxtil (moda) · `100011`–`100020` Hefesto Autopeças · `100021`–`100030` Deméter Alimentos · `100031`–`100040` Selene Cosméticos. Detalhes em [docs/banco-demo.md](docs/banco-demo.md).

## Configurar

Sem configuração, o Spool roda a demonstração. Para usar com a sua impressora, copie `spool.exemplo.toml` para `spool.toml` e ajuste:

```toml
dados = "C:/SpoolDados"        # histórico, layouts editados, saída e logs

[impressora]
tipo = "rede"                  # arquivo | rede | windows
host = "zebra-expedicao"
porta = 9100
```

Clientes novos: [docs/criar-modulo.md](docs/criar-modulo.md).

## Para quem é técnico

- Python 3.11, núcleo só com a biblioteca padrão; interface em um único HTML, sem CDN.
- Consultas SQL em arquivos, validadas (só `SELECT`/`WITH`, um comando, parâmetros `?` e `?*`) e liberadas por módulo (negado por padrão). O driver SQLite abre só leitura, com autorizador e sem `ATTACH`.
- O servidor do modo navegador escuta só em `127.0.0.1` e confere `Host` e `Origin`.
- Arquitetura e interfaces: [docs/arquitetura.md](docs/arquitetura.md).
- Testes: `python -m unittest discover -s tests -t .`

```
spool/        app, motor ZPL, banco, impressora, núcleo (módulos, layouts, histórico, expedição), interface
modulos/      um cliente por pasta (configuração)
demo/         banco SQLite fictício, consultas e planilha de exemplo
tests/        testes automatizados
```

## Versão completa

A versão aberta mostra como o Spool funciona. A versão completa é implantada na sua operação e inclui:

- instalador para Windows com atualização automática;
- criador de módulos dentro do programa, sem programar;
- conexão com o banco do seu ERP (SQL Server, Oracle e outros), com credenciais protegidas;
- auditoria de quem imprimiu o quê, em vários postos;
- regras sob medida, checklists, lista de separação e envio de PDF por e-mail;
- implantação com os seus clientes já configurados, treinamento e suporte.

Interessou? Abra uma *issue* com o assunto "Contato" ou chame pelo perfil do autor.

## Licença

[AGPL-3.0-or-later](LICENSE). Você pode usar, estudar e modificar. Se distribuir ou oferecer como serviço uma versão modificada, precisa publicar o código dela sob a mesma licença.
