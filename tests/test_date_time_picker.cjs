const test=require('node:test');const assert=require('node:assert/strict');
const {parseDate,parseTime,parseValue,formatDate,monthDays}=require('../static/date-time-picker.js');
test('local date validation includes leap years without UTC conversion',()=>{
 assert.equal(parseDate('2024-02-29').getDate(),29);assert.equal(parseDate('2023-02-29'),null);
 assert.equal(parseDate('2026-13-01'),null);assert.equal(parseDate('2026-04-31'),null);
 assert.equal(formatDate(parseDate('0099-12-31')),'0099-12-31');
});
test('minute precision and empty / malformed input',()=>{
 assert.deepEqual(parseTime('23:59'),[23,59]);for(const s of ['24:00','10:60','1:30',''])assert.equal(parseTime(s),null);
 assert.equal(parseValue('2026-10-28 14:30','datetime').time[0],14);
 assert.equal(parseValue('2026-02-30 14:30','datetime'),null);
});
test('calendar starts Monday, spans year boundary and leap day',()=>{
 const days=monthDays(2024,1);assert.equal(days.length,42);assert.equal(days[0].getDay(),1);
 assert(days.some(d=>formatDate(d)==='2024-02-29'));
 assert.equal(formatDate(monthDays(2027,0)[0]),'2026-12-28');
});

test('keyboard month movement clamps at month end',()=>{const {shiftMonth}=require('../static/date-time-picker.js');assert.equal(formatDate(shiftMonth(parseDate('2026-01-31'),1)),'2026-02-28');assert.equal(formatDate(shiftMonth(parseDate('2024-03-31'),-1)),'2024-02-29');});
