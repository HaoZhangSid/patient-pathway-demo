/* 共用日期显示的纯函数检查，不连接服务、数据库或浏览器。 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync(path.join(__dirname, "..", "pathway_generator", "web", "ui", "format.js"), "utf8");
function runtime() {
  const context = vm.createContext({});
  vm.runInContext(source, context, { filename:"ui/format.js" });
  return context.PathwayFormat;
}

test("日期共用层无须页面或医护状态即可载入", () => {
  const format = runtime();
  assert.equal(Object.isFrozen(format), true);
  assert.equal(typeof format.patientTimeParts, "function");
  assert.equal(typeof format.formatDate, "function");
  assert.equal(typeof format.formatSystemTime, "function");
});

test("患者日期保留年、月份和日期的原始精度", () => {
  const format = runtime();
  for (const [value, full, compact] of [
    ["2026", "2026", "2026"],
    ["2026-09", "September 2026", "Sept 2026"],
    ["2026-02-11", "11 February 2026", "11 Feb"],
  ]) {
    assert.equal(format.formatDate(value), full);
    assert.equal(format.formatDate(value, true), compact);
    assert.equal(format.patientTimeParts(value).clock, "");
    assert.doesNotMatch(format.formatDate(value), /00:00/);
  }
  assert.equal(format.formatDate({text:"2026-02-11"}), "11 February 2026");
});

test("患者时刻保留非零秒和原有小数精度，不添加不存在的秒", () => {
  const format = runtime();
  assert.equal(format.formatDate("2026-02-11T10:00:07.123456+02:00"), "Wednesday 11 February 2026 at 10:00:07.123456");
  assert.equal(format.formatDate("2026-02-11T10:00:00.125+02:00", true), "Wed 11 Feb · 10:00:00.125");
  assert.equal(format.patientTimeParts("2026-02-11T10:00:00.000+02:00").clock, "10:00");
  assert.equal(format.patientTimeParts("2026-02-11T10:00+02:00").clock, "10:00");
});

test("明确偏移的时刻按芬兰冬夏令时显示，负偏移不被当成缺失", () => {
  const format = runtime();
  for (const value of ["2026-02-11T08:00:00Z", "2026-02-11T03:00:00-05:00", "2026-02-11T11:00:00+03:00"]) {
    assert.equal(format.formatDate(value), "Wednesday 11 February 2026 at 10:00");
    assert.equal(format.patientTimeParts(value).day, "2026-02-11");
  }
  assert.equal(format.formatDate("2026-07-11T07:00:00Z"), "Saturday 11 July 2026 at 10:00");
  assert.equal(format.patientTimeParts("2026-02-11T23:30:00-05:00").day, "2026-02-12");
  assert.equal(format.patientTimeParts("2026-02-11T23:30:00-05:00").clock, "06:30");
});

test("芬兰夏令时切换按明确时间点转换，不沿用固定加两小时", () => {
  const format = runtime();
  for (const [value, clock] of [
    ["2026-03-29T00:30:00Z", "02:30"],
    ["2026-03-29T01:30:00Z", "04:30"],
    ["2026-10-25T00:30:00Z", "03:30"],
    ["2026-10-25T01:30:00Z", "03:30"],
  ]) assert.equal(format.patientTimeParts(value).clock, clock);
});

test("无时区临床时间与无时区系统UTC时间明确分开，不随电脑时区改变", (t) => {
  const previousTimezone = process.env.TZ;
  t.after(() => { if (previousTimezone === undefined) delete process.env.TZ; else process.env.TZ = previousTimezone; });
  const offsets = [];
  for (const timezone of ["Pacific/Honolulu", "Asia/Tokyo"]) {
    process.env.TZ = timezone;
    offsets.push(new Date("2026-02-11T00:00:00Z").getTimezoneOffset());
    const format = runtime();
    assert.equal(format.formatDate("2026-02-11T10:00:00"), "Wednesday 11 February 2026 at 10:00");
    assert.equal(format.formatDate("2026-07-11T10:00:00"), "Saturday 11 July 2026 at 10:00");
    assert.equal(format.formatSystemTime("2026-02-11 10:00:00"), "Finland time 11/02, 12:00");
    assert.equal(format.formatSystemTime("2026-07-11 10:00:00"), "Finland time 11/07, 13:00");
  }
  assert.notEqual(offsets[0], offsets[1]);
});

test("系统列表与发布历史共享转换，保留各自年月和芬兰时间提示", () => {
  const format = runtime();
  for (const value of ["2026-02-11 08:00:00", "2026-02-11T08:00:00Z", "2026-02-11T03:00:00-05:00", "2026-02-11T10:00:00+02:00"]) {
    assert.equal(format.formatSystemTime(value), "Finland time 11/02, 10:00");
    assert.equal(format.formatSystemTime(value, {includeYear:true, prefix:"", suffix:" (Finland time)"}), "11/02/2026, 10:00 (Finland time)");
  }
});

test("无效日期不会被自动改成另一天；系统缺少时刻不补午夜", () => {
  const format = runtime();
  for (const invalid of ["2026-02-30", "2026-02-30T10:00:00+02:00", "2026-13", "2026-01-01T25:00:00Z", "not a date"]) {
    assert.equal(format.formatDate(invalid), "Date and time need checking");
    assert.equal(format.patientTimeParts(invalid).clock, "");
  }
  for (const invalid of [null, "", "2026", "2026-09", "2026-02-11", "2026-02-30 10:00:00", "2026-02-11T03:00:00-99:00", "not a date"]) {
    assert.equal(format.formatSystemTime(invalid), "Time not recorded");
  }
  assert.equal(format.formatDate(null), "");
});
