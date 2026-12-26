-- Estoque por lote, validade e endereço. A validade mais curta sai primeiro.
-- modulos: atena, hefesto, demeter, selene
-- ?* = lista de referências
SELECT pr.referencia  AS REFERENCIA,
       pr.descricao   AS DESCRICAO,
       e.lote         AS LOTE,
       e.validade     AS VALIDADE,
       e.endereco     AS ENDERECO,
       e.quantidade   AS QTDE
FROM produtos pr
JOIN estoque e ON e.produto_id = pr.id
WHERE pr.referencia IN (?*)
ORDER BY pr.referencia, e.validade, e.lote
