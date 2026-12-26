-- Itens dos pedidos, prontos para virar volumes e etiquetas.
-- LOTE e VALIDADE: o lote que vence primeiro, só para produtos com controle de lote.
-- modulos: atena, hefesto, demeter, selene
-- ?* = lista de pedidos (número interno)
SELECT p.numero          AS PEDIDO,
       p.pedido_cliente  AS PEDIDO_CLIENTE,
       c.nome            AS CLIENTE,
       pr.referencia     AS REFERENCIA,
       pr.descricao      AS DESCRICAO,
       pr.cor            AS COR,
       pr.tamanho        AS TAMANHO,
       pr.ean            AS EAN,
       pr.unidade        AS UNIDADE,
       i.quantidade      AS QUANTIDADE,
       i.quantidade - i.quantidade_entregue AS QTDE_ENTREGAR,
       e.lote            AS LOTE,
       e.validade        AS VALIDADE
FROM pedidos p
JOIN clientes c      ON c.id = p.cliente_id
JOIN pedido_itens i  ON i.pedido_id = p.id
JOIN produtos pr     ON pr.id = i.produto_id
LEFT JOIN estoque e  ON e.id = (SELECT e2.id FROM estoque e2         -- lote que vence primeiro (só setores com lote)
                                WHERE e2.produto_id = pr.id AND pr.controla_lote = 1 AND e2.quantidade > 0
                                ORDER BY e2.validade, e2.lote LIMIT 1)
WHERE p.numero IN (?*)
ORDER BY p.numero, pr.referencia, pr.cor, pr.tamanho
