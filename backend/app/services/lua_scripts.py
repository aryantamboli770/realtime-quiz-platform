"""Atomic Valkey Lua scripts using Valkey TIME as the single authoritative clock."""

CREATE_ROOM_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, tokens_key]
-- ARGV: [title, host_token_hash, question_count, max_players, quiz_json, ttl]
local ttl = tonumber(ARGV[6])
local claimed = redis.call("SET", KEYS[1], "1", "EX", ttl, "NX")
if not claimed then
    return {"COLLISION"}
end

local t = redis.call("TIME")
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

redis.call(
    "HSET", KEYS[2],
    "title", ARGV[1],
    "status", "LOBBY",
    "host_token_hash", ARGV[2],
    "current_q", "-1",
    "question_count", ARGV[3],
    "max_players", ARGV[4],
    "created_at_ms", tostring(now_ms),
    "q_opened_at_ms", "0",
    "q_deadline_ms", "0"
)
redis.call("SET", KEYS[3], ARGV[5], "EX", ttl)
local host_tok = cjson.encode({role = "host", player_id = cjson.null})
redis.call("HSET", KEYS[4], ARGV[2], host_tok)

redis.call("EXPIRE", KEYS[2], ttl)
redis.call("EXPIRE", KEYS[4], ttl)
return {"OK", tostring(now_ms)}
"""

JOIN_ROOM_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, players_key, nicknames_key, tokens_key, scores_key, times_key]
-- ARGV: [player_id, display_nickname, norm_nickname, token_hash, ttl]
local ttl = tonumber(ARGV[5])
if redis.call("EXISTS", KEYS[2]) == 0 then
    return {"ERR", "ROOM_NOT_FOUND"}
end

local status = redis.call("HGET", KEYS[2], "status")
if status ~= "LOBBY" then
    return {"ERR", "GAME_ALREADY_STARTED"}
end

local max_players = tonumber(redis.call("HGET", KEYS[2], "max_players"))
local current_count = redis.call("HLEN", KEYS[4])
if current_count >= max_players then
    return {"ERR", "ROOM_FULL"}
end

if redis.call("SISMEMBER", KEYS[5], ARGV[3]) == 1 then
    return {"ERR", "NICKNAME_TAKEN"}
end

local t = redis.call("TIME")
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local player_obj = cjson.encode({
    player_id = ARGV[1],
    nickname = ARGV[2],
    token_hash = ARGV[4],
    joined_at_ms = now_ms
})
local token_obj = cjson.encode({role = "player", player_id = ARGV[1]})

redis.call("SADD", KEYS[5], ARGV[3])
redis.call("HSET", KEYS[4], ARGV[1], player_obj)
redis.call("HSET", KEYS[6], ARGV[4], token_obj)
redis.call("HSET", KEYS[7], ARGV[1], "0")
redis.call("HSET", KEYS[8], ARGV[1], "0")

for i = 1, 8 do
    redis.call("EXPIRE", KEYS[i], ttl)
end

return {"OK", tostring(current_count + 1)}
"""

START_GAME_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, players_key, nicknames_key, tokens_key, scores_key, times_key]
-- ARGV: [ttl]
local ttl = tonumber(ARGV[1])
if redis.call("EXISTS", KEYS[2]) == 0 then
    return {"ERR", "ROOM_NOT_FOUND"}
end

local status = redis.call("HGET", KEYS[2], "status")
if status ~= "LOBBY" then
    return {"ERR", "INVALID_STATE"}
end

if redis.call("HLEN", KEYS[4]) < 1 then
    return {"ERR", "NO_PLAYERS"}
end

local quiz = cjson.decode(redis.call("GET", KEYS[3]))
local q0 = quiz.questions[1]
local t = redis.call("TIME")
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local deadline_ms = now_ms + tonumber(q0.time_limit_sec) * 1000

redis.call(
    "HSET", KEYS[2],
    "status", "QUESTION_OPEN",
    "current_q", "0",
    "q_opened_at_ms", tostring(now_ms),
    "q_deadline_ms", tostring(deadline_ms)
)

for i = 1, 8 do
    redis.call("EXPIRE", KEYS[i], ttl)
end

return {"OK", "0", tostring(now_ms), tostring(deadline_ms)}
"""

NEXT_QUESTION_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, players_key, nicknames_key, tokens_key, scores_key, times_key]
-- ARGV: [ttl]
local ttl = tonumber(ARGV[1])
if redis.call("EXISTS", KEYS[2]) == 0 then
    return {"ERR", "ROOM_NOT_FOUND"}
end

local status = redis.call("HGET", KEYS[2], "status")
if status ~= "QUESTION_CLOSED" then
    return {"ERR", "INVALID_STATE"}
end

local next_q = tonumber(redis.call("HGET", KEYS[2], "current_q")) + 1
local q_count = tonumber(redis.call("HGET", KEYS[2], "question_count"))

if next_q >= q_count then
    redis.call("HSET", KEYS[2], "status", "FINISHED")
    for i = 1, 8 do
        redis.call("EXPIRE", KEYS[i], ttl)
    end
    return {"FINISHED"}
end

local quiz = cjson.decode(redis.call("GET", KEYS[3]))
local q = quiz.questions[next_q + 1]
local t = redis.call("TIME")
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local deadline_ms = now_ms + tonumber(q.time_limit_sec) * 1000

redis.call(
    "HSET", KEYS[2],
    "status", "QUESTION_OPEN",
    "current_q", tostring(next_q),
    "q_opened_at_ms", tostring(now_ms),
    "q_deadline_ms", tostring(deadline_ms)
)

for i = 1, 8 do
    redis.call("EXPIRE", KEYS[i], ttl)
end

return {"OPEN", tostring(next_q), tostring(now_ms), tostring(deadline_ms)}
"""

SUBMIT_ANSWER_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, players_key, nicknames_key, tokens_key, scores_key, times_key, answers_key]
-- ARGV: [player_id, q_idx, option_index, ttl]
local t = redis.call("TIME")
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local ttl = tonumber(ARGV[4])

if redis.call("EXISTS", KEYS[2]) == 0 then
    return {"ERR", "ROOM_NOT_FOUND"}
end

local status = redis.call("HGET", KEYS[2], "status")
if status ~= "QUESTION_OPEN" then
    return {"ERR", "INVALID_STATE"}
end

local current_q = tonumber(redis.call("HGET", KEYS[2], "current_q"))
local req_q = tonumber(ARGV[2])
if current_q ~= req_q then
    return {"ERR", "INVALID_STATE"}
end

if redis.call("HEXISTS", KEYS[4], ARGV[1]) == 0 then
    return {"ERR", "UNAUTHORIZED"}
end

local opened_ms = tonumber(redis.call("HGET", KEYS[2], "q_opened_at_ms"))
local deadline_ms = tonumber(redis.call("HGET", KEYS[2], "q_deadline_ms"))
if now_ms > deadline_ms then
    return {"ERR", "QUESTION_EXPIRED"}
end

local quiz = cjson.decode(redis.call("GET", KEYS[3]))
local q = quiz.questions[req_q + 1]
local opt_idx = tonumber(ARGV[3])
if opt_idx < 0 or opt_idx >= #q.options then
    return {"ERR", "INVALID_OPTION"}
end

if redis.call("HEXISTS", KEYS[9], ARGV[1]) == 1 then
    return {"ERR", "ALREADY_ANSWERED"}
end

local time_limit_ms = tonumber(q.time_limit_sec) * 1000
local elapsed_ms = now_ms - opened_ms
if elapsed_ms < 0 then
    elapsed_ms = 0
end
if elapsed_ms > time_limit_ms then
    elapsed_ms = time_limit_ms
end

local remaining_ms = deadline_ms - now_ms
if remaining_ms < 0 then
    remaining_ms = 0
end
if remaining_ms > time_limit_ms then
    remaining_ms = time_limit_ms
end

local is_correct = (opt_idx == tonumber(q.correct_index))
local points = 0
if is_correct then
    points = 500 + math.floor((500 * remaining_ms + math.floor(time_limit_ms / 2)) / time_limit_ms)
end

local ans_obj = cjson.encode({
    option_index = opt_idx,
    points = points,
    elapsed_ms = elapsed_ms,
    is_correct = is_correct,
    answered_at_ms = now_ms
})
redis.call("HSET", KEYS[9], ARGV[1], ans_obj)

if points > 0 then
    redis.call("HINCRBY", KEYS[7], ARGV[1], points)
end
if is_correct then
    redis.call("HINCRBY", KEYS[8], ARGV[1], elapsed_ms)
end

for i = 1, 9 do
    redis.call("EXPIRE", KEYS[i], ttl)
end

return {"OK", tostring(points), tostring(elapsed_ms), tostring(redis.call("HLEN", KEYS[9]))}
"""

CLOSE_QUESTION_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, players_key, nicknames_key, tokens_key, scores_key, times_key, answers_key]
-- ARGV: [expected_q_idx, ttl]
local ttl = tonumber(ARGV[2])
if redis.call("EXISTS", KEYS[2]) == 0 then
    return {"ERR", "ROOM_NOT_FOUND"}
end

local status = redis.call("HGET", KEYS[2], "status")
local current_q = tonumber(redis.call("HGET", KEYS[2], "current_q"))
if status ~= "QUESTION_OPEN" or current_q ~= tonumber(ARGV[1]) then
    return {"NOOP", status or ""}
end

redis.call("HSET", KEYS[2], "status", "QUESTION_CLOSED")
for i = 1, 9 do
    redis.call("EXPIRE", KEYS[i], ttl)
end

return {"OK", tostring(current_q)}
"""

END_GAME_LUA = """
-- KEYS: [claim_key, meta_key, quiz_key, players_key, nicknames_key, tokens_key, scores_key, times_key]
-- ARGV: [ttl]
local ttl = tonumber(ARGV[1])
if redis.call("EXISTS", KEYS[2]) == 0 then
    return {"ERR", "ROOM_NOT_FOUND"}
end

local status = redis.call("HGET", KEYS[2], "status")
if status == "FINISHED" then
    return {"ERR", "INVALID_STATE"}
end

redis.call("HSET", KEYS[2], "status", "FINISHED")
for i = 1, 8 do
    redis.call("EXPIRE", KEYS[i], ttl)
end

return {"OK", status}
"""
