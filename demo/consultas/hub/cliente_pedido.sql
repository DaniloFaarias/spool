-- Qual cliente (módulo) é dono de cada pedido. Usada pelo núcleo para rotear a impressão
-- e para barrar o pedido de outro cliente antes de imprimir.
-- ?* = lista de pedidos (número interno)
SELECT p.numero        AS PEDIDO,
       c.codigo        AS MODULO,
       c.nome          AS CLIENTE,
       p.pedido_cliente AS PEDIDO_CLIENTE,
       p.status        AS STATUS
FROM pedidos p
JOIN clientes c ON c.id = p.cliente_id
WHERE p.numero IN (?*)
