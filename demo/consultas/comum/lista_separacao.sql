-- Lista de separação de um pedido, na ordem dos endereços do armazém.
-- modulos: atena, hefesto, demeter, selene
-- ? = pedido (número interno)
SELECT e.endereco     AS ENDERECO,
       pr.referencia  AS REFERENCIA,
       pr.descricao   AS DESCRICAO,
       pr.cor         AS COR,
       pr.tamanho     AS TAMANHO,
       e.lote         AS LOTE,
       i.quantidade - i.quantidade_entregue AS QTDE
FROM pedidos p
JOIN pedido_itens i ON i.pedido_id = p.id
JOIN produtos pr    ON pr.id = i.produto_id
JOIN estoque e      ON e.id = (SELECT e2.id FROM estoque e2
                               WHERE e2.produto_id = pr.id AND e2.quantidade > 0
                               ORDER BY e2.validade, e2.lote LIMIT 1)
WHERE p.numero = CAST(? AS VARCHAR(100))
  AND i.quantidade > i.quantidade_entregue
ORDER BY e.endereco, pr.referencia
