-- Estoque total por referência (soma de todos os lotes e endereços).
-- modulos: atena, hefesto, demeter, selene
-- ?* = lista de referências
SELECT pr.referencia      AS REFERENCIA,
       MIN(pr.descricao)  AS DESCRICAO,
       SUM(e.quantidade)  AS QTDE_TOTAL
FROM produtos pr
JOIN estoque e ON e.produto_id = pr.id
WHERE pr.referencia IN (?*)
GROUP BY pr.referencia
ORDER BY pr.referencia
