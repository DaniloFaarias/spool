-- Quanto falta entregar por pedido.
-- modulos: atena, hefesto, demeter, selene
-- ?* = lista de pedidos (número interno)
SELECT p.numero          AS PEDIDO,
       p.pedido_cliente  AS PEDIDO_CLIENTE,
       SUM(i.quantidade - i.quantidade_entregue) AS QTDE_ENTREGAR
FROM pedidos p
JOIN pedido_itens i ON i.pedido_id = p.id
WHERE p.numero IN (?*)
GROUP BY p.numero, p.pedido_cliente
