--[[
	ModBot • Bate-Ponto Automático Roblox (Produção)
	Coloque este Script dentro de ServerScriptService na sua Place.
	Pré-requisito no Roblox Studio: Game Settings -> Security -> Allow HTTP Requests = ON
	Observação: Nenhum ID de canal do Discord é necessário aqui; todo roteamento fica no ModBot.
]]

local HttpService = game:GetService("HttpService")
local Players = game:GetService("Players")
local ServerStorage = game:GetService("ServerStorage")

local WEBHOOK_URL = "http://SEU_IP_OU_DOMINIO:8765/roblox/presence"
local API_SECRET = "SUA_API_SECRET"
local BATCH_FLUSH_INTERVAL = 10

type SessionInfo = {
	user_id: number,
	joined_at_utc: string,
	paused: boolean,
}

local activeSessions: { [number]: SessionInfo } = {}
local eventQueue: { { [string]: any } } = {}
local isFlushing = false

local function nowUtcIso(): string
	return DateTime.now():ToIsoDate()
end

local function enqueueEvent(userId: number, action: string, extra: { [string]: any }?)
	local item: { [string]: any } = {
		event_id = HttpService:GenerateGUID(false),
		user_id = userId,
		roblox_user_id = userId,
		action = action,
		place_id = game.PlaceId,
		job_id = game.JobId,
		occurred_at = nowUtcIso(),
	}
	if extra then
		for k, v in pairs(extra) do
			item[k] = v
		end
	end
	table.insert(eventQueue, item)
end

local function flushQueue(sync: boolean?)
	if isFlushing or #eventQueue == 0 then
		return
	end
	isFlushing = true

	local batch = eventQueue
	eventQueue = {}

	local body = HttpService:JSONEncode({
		place_id = game.PlaceId,
		job_id = game.JobId,
		events = batch,
	})

	local function doPost()
		local ok, res = pcall(function()
			return HttpService:RequestAsync({
				Url = WEBHOOK_URL,
				Method = "POST",
				Headers = {
					["Content-Type"] = "application/json",
					["roblox_place_id"] = tostring(game.PlaceId),
					["roblox_api_secret"] = API_SECRET,
				},
				Body = body,
			})
		end)
		if not ok then
			warn("[ModBot] Falha de rede ao enviar lote (" .. tostring(#batch) .. "): " .. tostring(res))
		elseif not res.Success and res.StatusCode ~= 409 then
			warn("[ModBot] HTTP " .. tostring(res.StatusCode) .. ": " .. tostring(res.Body))
		end
	end

	if sync then
		doPost()
		isFlushing = false
	else
		task.spawn(function()
			doPost()
			isFlushing = false
		end)
	end
end

Players.PlayerAdded:Connect(function(player: Player)
	activeSessions[player.UserId] = {
		user_id = player.UserId,
		joined_at_utc = nowUtcIso(),
		paused = false,
	}
	enqueueEvent(player.UserId, "player_join")
end)

Players.PlayerRemoving:Connect(function(player: Player)
	activeSessions[player.UserId] = nil
	enqueueEvent(player.UserId, "player_leave")
end)

-- Suporte opcional via BindableEvent no servidor para pausas manuais:
-- ServerStorage.ModBotPauseEvent:Fire(playerOrUserId, "pause_start" | "pause_end")
local pauseBindable = ServerStorage:FindFirstChild("ModBotPauseEvent")
if not pauseBindable then
	local created = Instance.new("BindableEvent")
	created.Name = "ModBotPauseEvent"
	created.Parent = ServerStorage
	pauseBindable = created
end

if pauseBindable and pauseBindable:IsA("BindableEvent") then
	pauseBindable.Event:Connect(function(target: Player | number, action: string)
		local uid = if typeof(target) == "Instance" and target:IsA("Player") then target.UserId else tonumber(target)
		if not uid then
			return
		end
		if action == "pause_start" or action == "pause_end" then
			local sess = activeSessions[uid]
			if sess then
				sess.paused = (action == "pause_start")
			end
			enqueueEvent(uid, action, { pause_type = "manual" })
		end
	end)
end

game:BindToClose(function()
	for uid, _ in pairs(activeSessions) do
		enqueueEvent(uid, "server_close")
	end
	table.clear(activeSessions)
	flushQueue(true)
end)

task.spawn(function()
	while true do
		task.wait(BATCH_FLUSH_INTERVAL)
		flushQueue(false)
	end
end)
