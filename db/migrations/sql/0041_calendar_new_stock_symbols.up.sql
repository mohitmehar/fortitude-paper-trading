-- The venue replaced its five US-stock perpetuals on 30 Nov 2026 (AAPLXUSD became
-- AAPLBUSD, and so on). Calendar events name instruments by symbol, so without this
-- an earnings or CPI row would stop showing on those five markets.
set local role fortitude_system;

update calendar_events
   set instruments = array_replace(array_replace(array_replace(array_replace(array_replace(instruments, 'QQQXUSD', 'QQQBUSD'),
    'SPYXUSD', 'SPYBUSD'),
    'NVDAXUSD', 'NVDABUSD'),
    'TSLAXUSD', 'TSLABUSD'),
    'AAPLXUSD', 'AAPLBUSD')
 where instruments && array['QQQXUSD', 'SPYXUSD', 'NVDAXUSD', 'TSLAXUSD', 'AAPLXUSD'];

reset role;
