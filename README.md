<div align="center">

# Spool

### Expedição sem erro de etiqueta

O Spool imprime a etiqueta certa de cada cliente direto na impressora térmica, monta os volumes a partir do pedido, barra o que está errado antes de sair e guarda o histórico de tudo o que foi impresso.

[![Licença AGPL-3.0](https://img.shields.io/badge/licen%C3%A7a-AGPL--3.0-FFC400)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-FFC400)
![258 testes](https://img.shields.io/badge/testes-258%20passando-16A34A)
![Zebra ZPL](https://img.shields.io/badge/impress%C3%A3o-ZPL%20%C2%B7%20Zebra-111827)

**[Site](https://danilofaarias.github.io/spool/)** · **[Ver funcionando](https://danilofaarias.github.io/spool/#como)** · **[Rodar a demonstração](#rodar-a-demonstração)** · **[Versão completa](#versão-completa-prévia)**

<img src="docs/img/gif/expedicao.gif" width="860" alt="Expedição: pedidos digitados, cliente identificado pelo número, volumes montados e etiquetas impressas">

</div>

> Esta é a **versão aberta**, de demonstração. Tudo aqui usa uma empresa e clientes fictícios e roda na hora, sem instalar nada além do Python.

## O problema

Cada cliente pede uma etiqueta diferente: campos, código de barras, quantidade de cópias, grade de tamanhos. Na maioria das expedições isso é feito à mão, em planilha, ou depende de uma pessoa que "sabe fazer a etiqueta do cliente X". Quando sai errado, vira retrabalho, multa ou carga recusada.

O Spool resolve com **um módulo por cliente**: a etiqueta, as regras e o jeito de montar volumes ficam configurados uma vez (`modulo.json` + `layout.json`), sem programar.

## Como funciona

<table>
<tr>
<td width="40%" valign="middle">

### 1 · Expedição
Digite ou bipe o pedido. O Spool descobre o cliente pelo número, busca os itens no banco, monta os volumes e confere antes de imprimir.

- Volumes por grade de cor × tamanho, por itens ou volume único
- Vários pedidos de clientes diferentes de uma vez: cada cliente ganha a própria fila
- Quantidade por caixa de cada produto (e tamanho) e a cor e o código que o cliente usa, cadastrados na tela ou importados de planilha
- Item sem código de barras ou sem saldo bloqueia
- Ajuste de quantidade por item e edição dos volumes (dividir, tirar, mudar o conteúdo) antes de imprimir
- Impressão direta na Zebra: rede (9100), fila do Windows ou arquivo

</td>
<td width="60%"><img src="docs/img/expedicao.png" alt="Expedição: pedido com volumes, grade de cor e tamanho e conferência"></td>
</tr>
<tr>
<td><img src="docs/img/gif/reposicao.gif" alt="Animação da reposição"></td>
<td valign="middle">

### 2 · Reposição
Perdeu uma etiqueta? Toda impressão fica no histórico, com versões, posto e horário. Marque só o volume que falta e reimprima, sem consultar o banco. Se a caixa mudou depois de impressa, corrija os volumes: o motivo fica registrado e a versão anterior continua guardada.

</td>
</tr>
<tr>
<td valign="middle">

### 3 · Editor de etiqueta
Arraste textos, campos, códigos de barras (Code128, Code39, EAN-13, ITF), QR, caixas, linhas, imagens e a tabela de grade. Cole um ZPL que você já usa e ele vira modelo editável. Salve, volte ao anterior ou restaure o padrão.

</td>
<td><img src="docs/img/gif/layouts.gif" alt="Animação do editor de etiqueta"></td>
</tr>
<tr>
<td><img src="docs/img/gif/estoque.gif" alt="Animação da consulta de estoque"></td>
<td valign="middle">

### 4 · Estoque
Saldo por referência e por lote, com validade e endereço no armazém.

</td>
</tr>
<tr>
<td valign="middle">

### 5 · Cadastros
Quantas peças de cada produto vão na caixa e como cada cliente chama a cor e a referência. O seu PRETO sai como 001 BLACK na etiqueta dele. Digite na tela ou importe uma planilha.

</td>
<td><img src="docs/img/gif/cadastros.gif" alt="Animação dos cadastros: quantidade por caixa e cores de cada cliente"></td>
</tr>
</table>

**Ajuda na própria tela:** o botão **? Ajuda** (ou F1) numera e explica cada parte que está visível, inclusive nas janelas de ajuste, e a tela Ajuda traz o passo a passo das tarefas.

**E também:** pedidos de CSV/Excel ou do banco (sempre só leitura) · romaneio em PDF com campo de conferência · etiqueta avulsa · funciona para moda, autopeças, alimentos, cosméticos e e-commerce · roda local, sem internet para imprimir.

## Segurança

O Spool **só lê** o banco da empresa: nunca grava, apaga ou altera um pedido. E não abre portas para fora do computador.

| Em todas as versões | |
|---|---|
| **Banco só leitura, com quatro travas** | conexão somente leitura, bloqueio de escrita na sessão, autorizador que só libera leitura e anexo de outros bancos desligado |
| **Consultas validadas** | só `SELECT`/`WITH`, um comando por arquivo, parâmetros separados do texto; cada consulta diz quais módulos podem usá-la (o resto é negado) |
| **Nada exposto na rede** | no modo navegador o servidor escuta só em `127.0.0.1`, com chave de sessão, conferência de `Host` e `Origin` e proteção contra uso dentro de outra página |
| **Histórico à prova de queda** | gravação atômica com cópia de segurança e recuperação automática; impressões simultâneas não se atropelam |
| **Auditável** | código aberto e 258 testes automáticos |

| 🔒 Na versão completa | |
|---|---|
| **Credenciais cifradas** | usuário e senha do ERP nunca ficam em texto aberto no disco |
| **Consultas cifradas** | as consultas ao ERP, que revelam a estrutura do banco, ficam protegidas |
| **Backup cifrado** | cópia do histórico, dos layouts e dos módulos, criada na tela e protegida por senha |
| **Auditoria por posto** | quem imprimiu, reimprimiu ou mudou uma etiqueta, quando e onde |

## Rodar a demonstração

Precisa do [Python 3.11](https://www.python.org/downloads/) ou mais novo.

```
git clone https://github.com/DaniloFaarias/spool.git
cd spool
python -m spool
```

Sem a biblioteca de janela, o Spool abre no navegador (só no seu computador, em `127.0.0.1`). As etiquetas da demonstração viram arquivos `.zpl` na pasta de saída; dá para conferir o desenho colando o conteúdo num visualizador de ZPL.

Opcional, para a janela própria, o romaneio em PDF e planilhas Excel:

```
python -m pip install pywebview reportlab openpyxl
```

### Roteiro de 2 minutos
1. **Início:** digite `100001 100011` e tecle Enter. O Spool reconhece os dois clientes, abre a Atena Têxtil e monta os volumes com a grade de cor e tamanho. Clique em **Imprimir**.
2. Clique em **Próximo cliente: Hefesto Autopeças**: é o `100011`, com outra etiqueta e outra regra de volumes.
3. Tecle **F2** em qualquer tela e digite `100002`: o pedido abre bloqueado, com o motivo.
4. **Planilha:** no Início, clique em **Abrir uma planilha de pedidos** e use `demo/pedidos_do_dia.csv`. São 4 pedidos de 3 clientes, e cada um cai na fila certa.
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
- Segurança em detalhe: veja a seção [Segurança](#segurança).
- Arquitetura e interfaces: [docs/arquitetura.md](docs/arquitetura.md).
- Testes: `python -m unittest discover -s tests -t .`

```
spool/        app, motor ZPL, banco, impressora, núcleo (módulos, layouts, histórico, expedição), interface
modulos/      um cliente por pasta (configuração)
demo/         banco SQLite fictício, consultas e planilha de exemplo
tests/        testes automatizados
```

## Versão completa (prévia)

A versão aberta mostra como o Spool funciona. A versão completa é implantada na sua operação, com os seus clientes já configurados.

<table>
<tr>
<td width="50%"><b>Criador de módulos</b><br>Cliente novo sem programar: um assistente gera o módulo, a etiqueta e as regras.<br><br><img src="docs/img/previa-criador-modulos.png" alt="Prévia do criador de módulos"></td>
<td width="50%"><b>Conexão com o ERP</b><br>SQL Server, Oracle, Firebird, MySQL e PostgreSQL, só leitura e com credenciais cifradas.<br><br><img src="docs/img/previa-conexao-erp.png" alt="Prévia da conexão com o ERP"></td>
</tr>
<tr>
<td><b>Postos e auditoria</b><br>Vários computadores, cada um com a sua impressora, no mesmo histórico.<br><br><img src="docs/img/previa-postos-auditoria.png" alt="Prévia de postos e auditoria"></td>
<td><b>Instalador e atualização</b><br>Instala como qualquer programa do Windows e guarda a versão anterior ao atualizar.<br><br><img src="docs/img/previa-instalador.png" alt="Prévia do instalador"></td>
</tr>
</table>

<sub>Telas ilustrativas: os recursos da versão completa estão em desenvolvimento e são entregues na implantação.</sub>

| Recurso | Aberta | Completa |
|---|:---:|:---:|
| Expedição, volumes e conferência antes de imprimir | ✅ | ✅ |
| Editor de etiqueta e importação de ZPL | ✅ | ✅ |
| Histórico, reposição e romaneio em PDF | ✅ | ✅ |
| Estoque por lote e validade | ✅ | ✅ |
| Pedidos por planilha (vários clientes no mesmo arquivo) e banco SQLite | ✅ | ✅ |
| Banco só leitura e servidor só local | ✅ | ✅ |
| Conexão com o banco do ERP | – | ✅ |
| Credenciais, consultas e backup cifrados | – | ✅ |
| Criador de módulos dentro do programa | – | ✅ |
| Vários postos com auditoria | – | ✅ |
| Instalador para Windows com atualização automática | – | ✅ |
| Regras sob medida, lista de separação e envio por e-mail | – | ✅ |
| Implantação, treinamento e suporte | – | ✅ |

**Quer ver com os seus clientes?** [Fale comigo pelo LinkedIn](https://www.linkedin.com/in/danilo-farias-borges-a7bb19239/).

## Licença

[AGPL-3.0-or-later](LICENSE). Você pode usar, estudar e modificar. Se distribuir ou oferecer como serviço uma versão modificada, precisa publicar o código dela sob a mesma licença.
