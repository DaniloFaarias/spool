-- Lotes de uma referência: validade, endereço e saldo. A validade mais curta sai primeiro.
-- Usada pela tela Estoque.
-- ? = referência
SELECT pr.referencia  AS REFERENCIA,
       pr.descricao   AS DESCRICAO,
       pr.cor         AS COR,
       pr.tamanho     AS TAMANHO,
       pr.ean         AS EAN,
       e.lote         AS LOTE,
       e.validade     AS VALIDADE,
       e.endereco     AS ENDERECO,
       e.quantidade   AS QTDE
FROM produtos pr
JOIN estoque e ON e.produto_id = pr.id
WHERE pr.referencia = CAST(? AS VARCHAR(100))
ORDER BY e.validade IS NULL, e.validade, e.lote, pr.cor, pr.tamanho
LIMIT 500
