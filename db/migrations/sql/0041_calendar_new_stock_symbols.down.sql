set local role fortitude_system;

update calendar_events
   set instruments = array_replace(array_replace(array_replace(array_replace(array_replace(instruments, 'QQQBUSD', 'QQQXUSD'),
    'SPYBUSD', 'SPYXUSD'),
    'NVDABUSD', 'NVDAXUSD'),
    'TSLABUSD', 'TSLAXUSD'),
    'AAPLBUSD', 'AAPLXUSD')
 where instruments && array['QQQBUSD', 'SPYBUSD', 'NVDABUSD', 'TSLABUSD', 'AAPLBUSD'];

reset role;
