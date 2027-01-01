-- akun_lonjakan
-- Hanya INSERT/UPDATE/DELETE. Dijalankan sekali dalam satu transaksi.

-- Akun paper Lonjakan (SPK). Bot juga membuatnya saat start bila belum ada, jadi aman dijalankan kapan saja.
INSERT INTO accounts (name, balance)
SELECT 'SPK', COALESCE((SELECT `value` + 0 FROM settings WHERE `key` = 'paper_start_equity'), 1000)
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE name = 'SPK');
