extends Node3D
## SHARC hybrid view: Godot 4 (Forward+) over the same Cesium ion content as the CesiumJS preview.
##
## Full visual and interactive parity with web/cesium_preview/app.js:
## - Terrestrial, indoor, country-wide, NTN, MSS-D2D, MSS-DC and composite (earth-station / space-station) scenes;
## - Engine-styled ground heat maps (engine_inr, psd, power, inr, sat_gain, sat_psd) with live cursor readout;
## - Beam cones, per-UE snapshot beams and 3D gain lobes, SNR serving links + click link budget, per-BS coloured
##   interference paths to the victim, true-scale first Fresnel zones, protection contours and water warnings;
## - Country borders, graticule and city labels, optional OSM buildings/trees/roads and rivers/lakes;
## - Snapshot playback, street-level walk mode, click-to-place scenario centre and instant TCP hot-reload.

const A := Basis(Vector3(1, 0, 0), Vector3(0, 0, -1), Vector3(0, 1, 0))   # ECEF -> Godot world axes
const TOKEN_CACHE := "user://cache/ion_session.dat"
const WGS84_A := 6378137.0
const WGS84_F := 1.0 / 298.257223563
const GROUND_LAYER := 1 << 19
const OBSTACLE_LAYER := 1 << 20   # OSM buildings: block Fresnel zones but are not the ground

const BASEMAPS := {
	"photo": {"title": "Photorealistic 3D (Google)", "assets": [2275207]},
	"osm": {"title": "World terrain + OSM buildings", "assets": [1, 96188], "imagery": 2},
	"terrain": {"title": "World terrain (Cesium)", "assets": [1], "imagery": 4},
}

const FACADE_HEX := [
	"d9d2c3", "cfc7b8", "e6e1d6", "b9a58e", "c9b79c", "a8b2bd",
	"d8cdb8", "bfae9a", "e0d6c5", "9fa8b0", "a8685a", "8d8f94",
]

var globe: CesiumGeoreference
var tileset: Cesium3DTileset
var tilesets: Array = []
var basemap := "photo"
var photo_asset_id := 2275207
var max_sse := 8.0
var ion_ready := false
var cam: Camera3D
var sun: DirectionalLight3D
var sun_enabled := true
var sun_cfg_cur := {"az_deg": 45.0, "el_deg": 40.0}
var env: Environment
var overlay: Node3D
var contour_holder: Node3D
var water_holder: Node3D
var interf_holder: Node3D
var links_holder: Node3D
var osm_holder: Node3D
var fresnel_group: Node3D

var ref_ecef: Array = [0.0, 0.0, 0.0]
var ref_lla := {"lat_deg": 0.0, "lon_deg": 0.0, "alt_m": 0.0}
var enu_to_ecef := Basis()
var origin_ecef: Array = [0.0, 0.0, 0.0]
var args := {}
var peer := StreamPeerTCP.new()
var inbox := ""
var started_ms := 0
var shot_taken := false

# Orbit & 2D/top-down camera
var orbit := false
var orbit_target := Vector3.ZERO
var orbit_heading := 0.0
var orbit_pitch := 45.0
var orbit_range := 1500.0
var orbit_home := {}
var sat_view_cfg := {}
var sat_view_on := false
var t_target := Vector3.ZERO
var t_heading := 0.0
var t_pitch := 45.0
var t_range := 1500.0
var mode_2d := false
var saved_pitch_3d := 45.0
var cine := false
var cine_t := 0.0

# Street view (first-person walk at eye level)
var street_on := false
var street_enu := Vector3.ZERO
var street_heading := 0.0
var street_pitch := 0.0
var street_eye := 1.7
var street_saved := {}

# Place scenario mode
var place_mode := false
var rmb_context_lla := {}

# Layer & overlay visibility state (persists across hot-reloads)
var layer_state := {
	"lyr_bs": true,
	"lyr_topology": true,
	"lyr_boresight": true,
	"lyr_ues": true,
	"lyr_beams": true,
	"lyr_lobes": false,
	"lyr_links": false,
	"lyr_interf": false,
	"lyr_victim": true,
	"lyr_sat": true,
	"lyr_footprint": true,
	"lyr_buildings": true,
	"lyr_borders": true,
	"lyr_grid": false,
	"lyr_env": true,
	"lyr_hydro": true,
	"lyr_water": true,
	"lyr_contour": true,
	"lyr_center": true,
	"fresnel": false,
}
var fresnel_exag := 1.0
var fresnel_on := false
var legend_in_view := true

# Ground elevation measurement on streamed 3D Tiles
var ground_h := 0.0
# Ground probe rays run from +9 km to -9 km around the reference altitude (covers any terrain, even when the
# scene reference altitude is 0 m on a high plateau).
const GROUND_PROBE_TOP_M := 9000.0
var ground_ok := false
var ground_next_ms := 0
var ground_tries := 0
var obst_incomplete := false   # some Fresnel path profile still has samples without tile data
var obst_cam_xf := Transform3D()
var obst_still_ms := 0
var obst_done_ms := 0
var ground_stable := 0
var ground_refine_until := 0   # after the lock the lift keeps refining for a while (tiles arrive in waves)
var ground_lock_meshes := 0
# Terrain draping: the engine scene is flat (z = height above the centre ground). Objects near the ground are registered
# with their flat engine position and moved onto the real terrain once the tiles under them are loaded.
const DRAPE_MAX_Z := 3000.0   # higher points (satellites, HAPS) keep their engine altitude
var drape_items: Array = []
var dz_cache := {}   # Vector2i(0.25 m grid) -> terrain height under that point, overlay frame
var drape_incomplete := false
var ground_last_meshes := -1
var ground_bodies: Array = []   # SharcGround colliders, freed when their tile mesh is hidden by a refinement
var style_next_ms := 0
var hud_next_ms := 0

# Heat maps & hover readout
var heat_layers: Array = []
var heat_idx := -1
var heat_touched := false
var heat_node: MeshInstance3D
var heat_textures: Array = []
var interf_meta := {}
var lobe_meta := {}

# Links & snapshot playback
var link_card_data: Array = []
var link_meshes: Array = []
var link_mark: MeshInstance3D
var ue_nodes: Array = []
var ue_pos0: Array = []
var snap_data := {}
var play_on := false
var play_idx := 0
var play_accum := 0.0

# Constellation interactive selection
var const_sat_nodes: Array = []
var const_beam_nodes: Array = []
var const_link_nodes: Array = []
var selected_const_sat := -1

# UI panels
var dof_attrs: CameraAttributesPractical
var hud: Label
var hud_help: Label
var hud_help_until_ms := 0
var help_open := false
var specs_panel: PanelContainer
var legend_panel: PanelContainer
var readout_panel: PanelContainer
var readout_label: Label
var left_column: VBoxContainer
var contrib_panel: PanelContainer
var link_panel: PanelContainer
var layers_panel: PanelContainer
var plots_panel: PanelContainer
var menu: PopupMenu
var credit: Control
var cards_on := false
var layer_checks := {}
var rmb_moved := 0.0
var lmb_moved := 0.0
var pick_demo := -1


func _ready() -> void:
	started_ms = Time.get_ticks_msec()
	args = _parse_args(OS.get_cmdline_user_args())
	var scene: Dictionary = _read_json(str(args.get("scene", "")))
	# Standalone / selftest runs keep lobes and fresnel visible when launched directly from CLI
	if not args.has("port"):
		layer_state["lyr_lobes"] = true
		layer_state["fresnel"] = true
		fresnel_on = true
	ref_ecef = scene.get("reference_ecef", ref_ecef)
	ref_lla = scene.get("reference", ref_lla)
	enu_to_ecef = _basis(scene.get("enu_to_ecef", [[1, 0, 0], [0, 1, 0], [0, 0, 1]]))
	photo_asset_id = int(scene.get("ion_asset", 2275207))
	_build_globe(ref_lla, photo_asset_id, float(scene.get("max_sse", 8.0)))
	_build_world(scene.get("sun", {}))
	overlay = Node3D.new()
	overlay.name = "EngineScene"
	add_child(overlay)
	orbit = args.has("orbit")
	_build_hud()
	_build_specs(scene.get("specs", []))
	_build_panels(scene)
	_build_overlay(scene)
	_build_menu()
	if scene.has("camera"):
		apply_camera(scene["camera"])
		if orbit:
			_orbit_from_pose(scene["camera"])
	if args.has("basemap"):
		_set_basemap(str(args["basemap"]))
	if args.has("satview") and orbit:
		_frame_satellite()
		orbit_range = t_range
		orbit_target = t_target
		orbit_heading = t_heading
		orbit_pitch = t_pitch
		_apply_orbit()
	cards_on = args.has("cards")
	if not cards_on:
		for c in [specs_panel, contrib_panel, layers_panel, plots_panel]:
			if c != null:
				c.visible = false
		if hud != null and hud.get_meta("panel", null) != null:
			(hud.get_meta("panel") as Control).visible = false
	if args.has("heat") and not heat_layers.is_empty():
		heat_touched = true
		heat_idx = clampi(int(args["heat"]), 0, heat_layers.size() - 1)
		_show_heat()
	elif int(scene.get("default_heat", -1)) >= 0 and int(scene.get("default_heat", -1)) < heat_layers.size():
		heat_idx = int(scene["default_heat"])
		_show_heat()
	if args.has("pick"):
		pick_demo = int(args["pick"])
	if args.has("selftest") and fresnel_group != null:
		_fresnel_selftest()
	if args.has("port"):
		peer.connect_to_host("127.0.0.1", int(args["port"]))
	print("SHARC hybrid view ready: ", scene.get("models", []).size(), " models, ",
		scene.get("segments", []).size(), " beams, ", scene.get("points", []).size(), " points")
	if args.has("quit"):
		get_tree().quit()


func _process(delta: float) -> void:
	_poll_socket()
	if street_on:
		_step_street(delta)
	elif orbit:
		_step_orbit(delta)
	if play_on:
		_step_snapshots(delta)
	for ts in tilesets:
		(ts as Cesium3DTileset).update_tileset(globe.get_tx_engine_to_ecef() * cam.global_transform)
	if pick_demo >= 0 and Time.get_ticks_msec() - started_ms > 12000 and not link_card_data.is_empty():
		var lk: Dictionary = link_card_data[mini(pick_demo, link_card_data.size() - 1)]
		pick_demo = -1
		var mid := overlay.to_global((_gz(_vec(lk["a"])) + _gz(_vec(lk["b"]))) * 0.5)
		_pick_link(cam.unproject_position(mid))
	if args.has("shot") and not shot_taken:
		_maybe_shot()
	if basemap != "photo" and Time.get_ticks_msec() >= style_next_ms:
		style_next_ms = Time.get_ticks_msec() + 1000
		_style_tiles()
	if tileset != null and (not ground_ok or Time.get_ticks_msec() < ground_refine_until) \
			and Time.get_ticks_msec() >= ground_next_ms:
		ground_next_ms = Time.get_ticks_msec() + (1000 if not ground_ok else 2000)
		_measure_ground()
	if ground_ok and ((obst_incomplete and fresnel_on) or drape_incomplete) and cam != null:
		# Cesium only streams tiles inside the view, so a path profile fills in as the user looks around:
		# re-sample once the camera has been still for 1.5 s.
		var xf := cam.global_transform
		if not xf.is_equal_approx(obst_cam_xf):
			obst_cam_xf = xf
			obst_still_ms = Time.get_ticks_msec()
		elif Time.get_ticks_msec() - obst_still_ms > 1500 and obst_still_ms > obst_done_ms:
			obst_done_ms = Time.get_ticks_msec()
			if drape_incomplete:
				_drape_overlay()
			if obst_incomplete and fresnel_on:
				_check_fresnel_obstruction()
	if hud != null and Time.get_ticks_msec() >= hud_next_ms:
		hud_next_ms = Time.get_ticks_msec() + 500
		_update_hud()


func _exit_tree() -> void:
	_forget_token()


# ---------------------------------------------------------------------------------------------- Cesium & World
func _build_globe(ref: Dictionary, asset_id: int, max_sse_in: float) -> void:
	globe = CesiumGeoreference.new()
	globe.name = "CesiumGeoreference"
	add_child(globe)
	globe.origin_type = 0
	globe.latitude = float(ref.get("lat_deg", 0.0))
	globe.longitude = float(ref.get("lon_deg", 0.0))
	globe.altitude = float(ref.get("alt_m", 0.0)) + 500.0
	globe.global_rotation_degrees = Vector3(-90, 0, 0)
	var token := OS.get_environment("SHARC_ION_TOKEN")
	if token == "":
		push_warning("SHARC: no Cesium ion token (SHARC_ION_TOKEN): engine scene only, no photorealistic tiles")
	else:
		var config := CesiumGDConfig.new()
		config.name = "CesiumGDConfig"
		add_child(config)
		config.accessToken = token
		ion_ready = true
		max_sse = max_sse_in
		_set_basemap("photo", asset_id)
	cam = Camera3D.new()
	cam.name = "Camera"
	cam.near = 1.0
	cam.far = 2.5e6
	add_child(cam)
	cam.current = true


func _set_basemap(mode: String, photo_asset: int = 2275207) -> void:
	if not ion_ready or not BASEMAPS.has(mode):
		return
	for t in tilesets:
		(t as Node).queue_free()
	tilesets.clear()
	tileset = null
	basemap = mode
	if env != null:
		# Draped Bing imagery is lit by the sun (photogrammetry is not): lift exposure so it is not murky.
		env.tonemap_exposure = 1.0 if mode == "photo" else 1.8
	var ids: Array = (BASEMAPS[mode]["assets"] as Array).duplicate()
	if mode == "photo":
		ids = [photo_asset]
	for id in ids:
		var ts := Cesium3DTileset.new()
		ts.name = "Cesium3DTileset_%d" % int(id)
		ts.data_source = 0
		ts.ion_asset_id = int(id)
		ts.maximum_screen_space_error = max_sse
		# Raster imagery draped on the terrain (ion asset 2 = Bing Maps aerial, 4 = Bing Maps road);
		# without it Cesium World Terrain renders as a bare dark mesh.
		if int(id) == 1 and BASEMAPS[mode].has("imagery"):
			var ov := CesiumIonRasterOverlay.new()
			ov.name = "Imagery"
			ov.asset_id = int(BASEMAPS[mode]["imagery"])
			ts.add_child(ov)
		globe.add_child(ts)
		ts.rotation_degrees = Vector3(90, 0, 0)
		tilesets.append(ts)
	tileset = tilesets[0]
	ground_h = 0.0
	ground_ok = false
	ground_tries = 0
	ground_stable = 0
	ground_last_meshes = -1
	dz_cache.clear()
	ground_next_ms = 0
	_sync_osm_visibility()
	if overlay != null:
		_place_overlay()


func _sync_osm_visibility() -> void:
	# Extruded OSM buildings/trees only show when photogrammetry / Cesium OSM 3D Tiles are not already drawing them
	if osm_holder != null:
		var show_env: bool = bool(layer_state.get("lyr_env", true)) and basemap == "terrain"
		osm_holder.visible = show_env


func apply_camera(pose: Dictionary) -> void:
	var o: Array = pose["o"]
	origin_ecef = [float(o[0]), float(o[1]), float(o[2])]
	globe.ecefX = origin_ecef[0]
	globe.ecefY = origin_ecef[1]
	globe.ecefZ = origin_ecef[2]
	var d := A * _vec(pose["d"])
	var u := A * _vec(pose["u"])
	var r := A * _vec(pose["r"])
	cam.global_transform = Transform3D(Basis(r, u, -d).orthonormalized(), Vector3.ZERO)
	if pose.has("fovy_deg"):
		cam.fov = float(pose["fovy_deg"])
	var dist_ref := Vector3(
		float(origin_ecef[0]) - float(ref_ecef[0]),
		float(origin_ecef[1]) - float(ref_ecef[1]),
		float(origin_ecef[2]) - float(ref_ecef[2])
	).length()
	if street_on:
		cam.near = 0.25
		cam.far = 250000.0
	else:
		var rng := maxf(dist_ref, orbit_range)
		cam.near = clampf(rng * 0.0005, 0.35, 4000.0)
		cam.far = maxf(rng * 25.0, 2.5e6)
	_place_overlay()


func _place_overlay() -> void:
	if overlay == null:
		return
	var dx: float = float(ref_ecef[0]) - float(origin_ecef[0])
	var dy: float = float(ref_ecef[1]) - float(origin_ecef[1])
	var dz: float = float(ref_ecef[2]) - float(origin_ecef[2])
	overlay.global_transform = Transform3D(
		A * enu_to_ecef,
		A * Vector3(dx, dy, dz) + (A * enu_to_ecef) * Vector3(0, 0, ground_h)
	)
	if env != null:
		var up := (A * enu_to_ecef) * Vector3(0, 0, 1)
		env.sky_rotation = _basis_y_to(up).get_euler()
	_aim_sun()


func _aim_sun() -> void:
	if sun == null:
		return
	sun.visible = sun_enabled
	var az := deg_to_rad(float(sun_cfg_cur.get("az_deg", 45.0)))
	var el := deg_to_rad(clampf(float(sun_cfg_cur.get("el_deg", 35.0)), 5.0, 75.0))
	var to_sun_enu := Vector3(cos(el) * cos(az), cos(el) * sin(az), sin(el))
	var to_sun := (A * enu_to_ecef) * to_sun_enu
	sun.global_transform = Transform3D(Basis.looking_at(-to_sun, (A * enu_to_ecef) * Vector3(0, 0, 1)), Vector3.ZERO)


# ---------------------------------------------------------------------------------------------- Orbit & Street Cameras
func _orbit_from_pose(pose: Dictionary) -> void:
	var o: Array = pose["o"]
	var rel := Vector3(float(o[0]) - float(ref_ecef[0]), float(o[1]) - float(ref_ecef[1]), float(o[2]) - float(ref_ecef[2]))
	var cam_enu := enu_to_ecef.transposed() * rel
	var dir := enu_to_ecef.transposed() * _vec(pose["d"])
	orbit_target = Vector3.ZERO
	orbit_range = float(args["range"]) if args.has("range") else maxf(cam_enu.length(), 40.0)
	orbit_heading = rad_to_deg(atan2(dir.x, dir.y))
	orbit_pitch = clampf(rad_to_deg(asin(clampf(-dir.z, -1.0, 1.0))), 3.0, 89.0)
	if args.has("pitch"):
		orbit_pitch = clampf(float(args["pitch"]), 3.0, 89.0)
	if args.has("heading"):
		orbit_heading = float(args["heading"])
	orbit_home = {"t": orbit_target, "r": orbit_range, "h": orbit_heading, "p": orbit_pitch}
	t_target = orbit_target
	t_range = orbit_range
	t_heading = orbit_heading
	t_pitch = orbit_pitch
	_apply_orbit()


func _step_orbit(delta: float) -> void:
	if cine:
		cine_t += delta
		t_heading = fposmod(t_heading + 4.0 * delta, 360.0)
		t_pitch = 27.0 + 9.0 * sin(cine_t * 0.12)
		t_range = float(orbit_home.get("r", 1500.0)) * (0.55 + 0.12 * sin(cine_t * 0.08))
	var k := 1.0 - exp(-6.0 * delta)
	var dh := fposmod(t_heading - orbit_heading + 180.0, 360.0) - 180.0
	orbit_heading = fposmod(orbit_heading + dh * k, 360.0)
	orbit_pitch += (t_pitch - orbit_pitch) * k
	orbit_range *= pow(maxf(t_range, 10.0) / maxf(orbit_range, 10.0), k)
	orbit_target = orbit_target.lerp(t_target, k)
	if absf(dh) > 0.001 or absf(t_pitch - orbit_pitch) > 0.001 or absf(t_range / orbit_range - 1.0) > 0.0005 \
			or orbit_target.distance_to(t_target) > 0.01:
		_apply_orbit()


func _apply_orbit() -> void:
	var h := deg_to_rad(orbit_heading)
	var p := deg_to_rad(orbit_pitch)
	var dir := Vector3(sin(h) * cos(p), cos(h) * cos(p), -sin(p))
	var up := Vector3(sin(h) * sin(p), cos(h) * sin(p), cos(p))
	var cam_enu := orbit_target + Vector3(0.0, 0.0, ground_h) - orbit_range * dir
	var o_off := enu_to_ecef * cam_enu
	var d := enu_to_ecef * dir
	var u := enu_to_ecef * up
	var r := d.cross(u)
	var fog_base := 0.07 if basemap == "photo" else 0.015
	env.fog_density = (0.0 if orbit_range > 1.5e5 else fog_base / maxf(orbit_range, 200.0))
	if dof_attrs != null:
		dof_attrs.dof_blur_far_enabled = orbit_range < 80000.0
		dof_attrs.dof_blur_far_distance = maxf(orbit_range * 2.5, 1500.0)
		dof_attrs.dof_blur_far_transition = maxf(orbit_range * 2.5, 1500.0)
	if fresnel_group != null:
		fresnel_group.visible = fresnel_on and orbit_range < 12000.0
	apply_camera({
		"o": [float(ref_ecef[0]) + o_off.x, float(ref_ecef[1]) + o_off.y, float(ref_ecef[2]) + o_off.z],
		"d": [d.x, d.y, d.z], "u": [u.x, u.y, u.z], "r": [r.x, r.y, r.z],
	})


func _set_street(on: bool) -> void:
	if on == street_on:
		return
	street_on = on
	if street_on:
		cine = false
		street_saved = {"t": t_target, "r": t_range, "h": t_heading, "p": t_pitch}
		street_enu = Vector3(orbit_target.x, orbit_target.y, 0.0)
		street_heading = deg_to_rad(orbit_heading)
		street_pitch = 0.0
		street_eye = 1.7
		_apply_street()
	else:
		if not street_saved.is_empty():
			t_target = street_saved["t"]
			t_range = street_saved["r"]
			t_heading = street_saved["h"]
			t_pitch = street_saved["p"]
			orbit_target = t_target
			orbit_range = t_range
			orbit_heading = t_heading
			orbit_pitch = t_pitch
		_apply_orbit()
	_send_event({"type": "tool_state", "key": "street", "on": street_on})


func _step_street(delta: float) -> void:
	var spd := (14.0 if Input.is_key_pressed(KEY_SHIFT) else 4.0) * delta
	var fwd := 0.0
	var right := 0.0
	if Input.is_key_pressed(KEY_W) or Input.is_key_pressed(KEY_UP):
		fwd += 1.0
	if Input.is_key_pressed(KEY_S) or Input.is_key_pressed(KEY_DOWN):
		fwd -= 1.0
	if Input.is_key_pressed(KEY_D) or Input.is_key_pressed(KEY_RIGHT):
		right += 1.0
	if Input.is_key_pressed(KEY_A) or Input.is_key_pressed(KEY_LEFT):
		right -= 1.0
	if Input.is_key_pressed(KEY_E):
		street_eye = minf(60.0, street_eye + 3.0 * delta)
	if Input.is_key_pressed(KEY_Q):
		street_eye = maxf(1.0, street_eye - 3.0 * delta)
	if fwd != 0.0 or right != 0.0 or Input.is_key_pressed(KEY_E) or Input.is_key_pressed(KEY_Q):
		street_enu.x += (sin(street_heading) * fwd + cos(street_heading) * right) * spd
		street_enu.y += (cos(street_heading) * fwd - sin(street_heading) * right) * spd
		_apply_street()


func _apply_street() -> void:
	# Follow real tile elevation under the walker when colliders exist
	var local_z := _sample_tile_z_at(street_enu.x, street_enu.y)
	# local_z is relative to the lifted overlay, so add the measured ground lift to get reference-ENU height
	var cam_enu := Vector3(street_enu.x, street_enu.y, ground_h + local_z + street_eye)
	var dir := Vector3(sin(street_heading) * cos(street_pitch), cos(street_heading) * cos(street_pitch), sin(street_pitch))
	var up := Vector3(-sin(street_heading) * sin(street_pitch), -cos(street_heading) * sin(street_pitch), cos(street_pitch))
	var o_off := enu_to_ecef * cam_enu
	var d := enu_to_ecef * dir
	var u := enu_to_ecef * up
	var r := d.cross(u)
	env.fog_density = 0.00045
	if dof_attrs != null:
		dof_attrs.dof_blur_far_enabled = false
	apply_camera({
		"o": [float(ref_ecef[0]) + o_off.x, float(ref_ecef[1]) + o_off.y, float(ref_ecef[2]) + o_off.z],
		"d": [d.x, d.y, d.z], "u": [u.x, u.y, u.z], "r": [r.x, r.y, r.z],
	})


func _sample_tile_z_at(ex: float, ey: float) -> float:
	if overlay == null:
		return 0.0
	var top_w := overlay.to_global(Vector3(ex, ey, 600.0))
	var bot_w := overlay.to_global(Vector3(ex, ey, -300.0))
	var q := PhysicsRayQueryParameters3D.create(top_w, bot_w, GROUND_LAYER)
	var hit := get_world_3d().direct_space_state.intersect_ray(q)
	if not hit.is_empty():
		return overlay.to_local(hit["position"] as Vector3).z
	return 0.0


# ---------------------------------------------------------------------------------------------- Input & Picking
func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventMouseMotion:
		var mm := event as InputEventMouseMotion
		_update_heat_readout(mm.position)
		if street_on:
			if mm.button_mask & (MOUSE_BUTTON_MASK_LEFT | MOUSE_BUTTON_MASK_RIGHT):
				street_heading = fposmod(street_heading + mm.relative.x * 0.004, TAU)
				street_pitch = clampf(street_pitch - mm.relative.y * 0.004, -1.2, 1.2)
				_apply_street()
			return
		if not orbit:
			return
		if mm.button_mask & MOUSE_BUTTON_MASK_LEFT:
			cine = false
			lmb_moved += mm.relative.length()
			if Input.is_key_pressed(KEY_SHIFT) or Input.is_key_pressed(KEY_CTRL):
				t_pitch = clampf(t_pitch + mm.relative.y * 0.25, 3.0, 89.0)
			else:
				t_heading = fposmod(t_heading + mm.relative.x * 0.25, 360.0)
				if not mode_2d:
					t_pitch = clampf(t_pitch + mm.relative.y * 0.2, 3.0, 89.0)
		elif mm.button_mask & (MOUSE_BUTTON_MASK_RIGHT | MOUSE_BUTTON_MASK_MIDDLE):
			cine = false
			rmb_moved += mm.relative.length()
			var h := deg_to_rad(t_heading)
			var right := Vector3(cos(h), -sin(h), 0.0)
			var fwd := Vector3(sin(h), cos(h), 0.0)
			var k := t_range * 0.0015
			t_target += (-right * mm.relative.x + fwd * mm.relative.y) * k
	elif event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		if street_on:
			return
		if not orbit:
			return
		if mb.button_index == MOUSE_BUTTON_LEFT:
			if mb.double_click and mb.pressed:
				var gp = _ground_enu_at(mb.position)
				if gp != null:
					t_target = Vector3((gp as Vector3).x, (gp as Vector3).y, 0.0)
					t_range = maxf(t_range * 0.42, 25.0)
					t_pitch = maxf(t_pitch, 30.0)
				return
			if mb.pressed:
				lmb_moved = 0.0
			elif lmb_moved < 4.0:
				if place_mode:
					_commit_place_at(mb.position)
				elif not _pick_constellation_sat(mb.position):
					_pick_link(mb.position)
		if mb.button_index == MOUSE_BUTTON_RIGHT:
			if mb.pressed:
				rmb_moved = 0.0
			elif rmb_moved < 4.0 and menu != null:
				_open_menu(mb.position)
		if mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_UP:
			t_range = maxf(t_range * 0.84, 8.0)
		elif mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			t_range = minf(t_range * 1.19, 1.2e8)
	elif event is InputEventKey and (event as InputEventKey).pressed:
		var key := (event as InputEventKey).keycode
		if key == KEY_ESCAPE:
			if street_on:
				_set_street(false)
			elif place_mode:
				_set_place_mode(false)
			elif selected_const_sat >= 0:
				_select_const_sat(-1)
			return
		if street_on or not orbit:
			return
		if key == KEY_R or key == KEY_HOME:
			_reset_view()
		elif key == KEY_N:
			t_heading = 0.0
		elif key == KEY_V:
			_frame_satellite()
		elif key == KEY_T:
			_toggle_2d_mode()
		elif key == KEY_C:
			cine = not cine
			cine_t = 0.0
		elif key == KEY_M:
			_cycle_basemap()
		elif key == KEY_I and specs_panel != null:
			specs_panel.visible = not specs_panel.visible
		elif key == KEY_P:
			_save_screenshot()
		elif key == KEY_H:
			help_open = not help_open
			hud_help_until_ms = 0
			_update_hud()
		elif key == KEY_F and fresnel_group != null:
			_cycle_fresnel()
		elif key == KEY_L:
			_set_layer("fresnel", not fresnel_on)
		elif key == KEY_Y:
			_cycle_heat()
		elif key == KEY_G and plots_panel != null:
			plots_panel.visible = not plots_panel.visible
		elif key == KEY_B and contrib_panel != null:
			contrib_panel.visible = not contrib_panel.visible
		elif key == KEY_K:
			legend_in_view = not legend_in_view
			_refresh_legend()


func _ground_enu_at(screen_pos: Vector2) -> Variant:
	if cam == null or overlay == null:
		return null
	var ray_o := cam.project_ray_origin(screen_pos)
	var ray_d := cam.project_ray_normal(screen_pos)
	var q := PhysicsRayQueryParameters3D.create(ray_o, ray_o + ray_d * minf(cam.far * 0.8, 2.0e5), GROUND_LAYER)
	var hit := get_world_3d().direct_space_state.intersect_ray(q)
	if not hit.is_empty():
		return overlay.to_local(hit["position"] as Vector3)
	# Plane intersection with overlay horizontal ground (z = 0 in overlay local space)
	var n_w := (overlay.global_transform.basis * Vector3(0, 0, 1)).normalized()
	var p0_w := overlay.global_transform.origin
	var denom := ray_d.dot(n_w)
	if absf(denom) < 1e-5:
		return null
	var t := (p0_w - ray_o).dot(n_w) / denom
	if t <= 0.0:
		return null
	return overlay.to_local(ray_o + ray_d * t)


func _enu_to_lla(enu: Vector3) -> Dictionary:
	var ecef_off := enu_to_ecef * Vector3(enu.x, enu.y, enu.z)
	var x := float(ref_ecef[0]) + ecef_off.x
	var y := float(ref_ecef[1]) + ecef_off.y
	var z := float(ref_ecef[2]) + ecef_off.z
	var e2 := WGS84_F * (2.0 - WGS84_F)
	var lon := atan2(y, x)
	var p := sqrt(x * x + y * y)
	var lat := atan2(z, maxf(p * (1.0 - e2), 1e-9))
	var alt := 0.0
	for _i in range(5):
		var sl := sin(lat)
		var n := WGS84_A / sqrt(1.0 - e2 * sl * sl)
		alt = p / maxf(cos(lat), 1e-9) - n if absf(lat) < 1.3 else z / sl - n * (1.0 - e2)
		lat = atan2(z, maxf(p * (1.0 - e2 * n / maxf(n + alt, 1.0)), 1e-9))
	return {"lat": rad_to_deg(lat), "lon": rad_to_deg(lon), "alt": alt}


func _set_place_mode(on: bool) -> void:
	place_mode = on
	Input.set_default_cursor_shape(Input.CURSOR_CROSS if place_mode else Input.CURSOR_ARROW)
	_send_event({"type": "tool_state", "key": "place", "on": place_mode})


func _commit_place_at(screen_pos: Vector2) -> void:
	var gp = _ground_enu_at(screen_pos)
	_set_place_mode(false)
	if gp == null:
		return
	var lla := _enu_to_lla(gp as Vector3)
	_send_event({"type": "place_center", "lat": lla["lat"], "lon": lla["lon"]})


func _toggle_2d_mode() -> void:
	mode_2d = not mode_2d
	if mode_2d:
		saved_pitch_3d = t_pitch
		t_pitch = 89.0
		t_heading = 0.0
	else:
		t_pitch = clampf(saved_pitch_3d, 15.0, 75.0)


# ---------------------------------------------------------------------------------------------- UI Commands & Reload
func _apply_ui(msg: Dictionary) -> void:
	match str(msg.get("cmd", "")):
		"layer":
			var key := str(msg.get("key", ""))
			var on := bool(msg.get("on", true))
			if layer_checks.has(key):
				(layer_checks[key] as CheckBox).set_pressed_no_signal(on)
			_set_layer(key, on)
		"panel":
			var panel: Control = {"specs": specs_panel, "contrib": contrib_panel, "plots": plots_panel,
					"layers": layers_panel}.get(str(msg.get("name", "")))
			if panel != null:
				panel.visible = bool(msg.get("on", true))
		"heat":
			heat_touched = true
			heat_idx = clampi(int(msg.get("idx", -1)), -1, heat_layers.size() - 1)
			_show_heat()
		"fresnel_scale":
			_set_fresnel_exaggeration(float(msg.get("k", 1.0)))
		"basemap":
			_set_basemap(str(msg.get("mode", "photo")), photo_asset_id)
		"cine":
			cine = bool(msg.get("on", false))
			cine_t = 0.0
		"play":
			_set_play(bool(msg.get("on", false)))
		"street":
			_set_street(bool(msg.get("on", false)))
		"place":
			_set_place_mode(bool(msg.get("on", false)))
		"sun":
			sun_enabled = bool(msg.get("on", true))
			_aim_sun()
		"legend":
			legend_in_view = bool(msg.get("on", true))
			_refresh_legend()
		"mode_2d":
			_toggle_2d_mode()
		"frame_sat":
			_frame_satellite()
		"reset":
			_reset_view()
		"shot":
			_save_screenshot()


func _reload_scene(scene_path: String, keep_cam: bool) -> void:
	var scene: Dictionary = _read_json(scene_path)
	if scene.is_empty():
		return
	var new_ref: Dictionary = scene.get("reference", ref_lla)
	var ref_moved: bool = absf(float(new_ref.get("lat_deg", 0.0)) - float(ref_lla.get("lat_deg", 0.0))) > 1e-6 \
		or absf(float(new_ref.get("lon_deg", 0.0)) - float(ref_lla.get("lon_deg", 0.0))) > 1e-6
	ref_ecef = scene.get("reference_ecef", ref_ecef)
	ref_lla = new_ref
	enu_to_ecef = _basis(scene.get("enu_to_ecef", [[1, 0, 0], [0, 1, 0], [0, 0, 1]]))
	sun_cfg_cur = scene.get("sun", sun_cfg_cur)
	if ref_moved:
		ground_h = 0.0
		ground_ok = false
		ground_tries = 0
		ground_stable = 0
		ground_last_meshes = -1
		dz_cache.clear()
		ground_next_ms = 0
	_set_play(false)
	for c in overlay.get_children():
		c.queue_free()
	heat_node = null
	link_mark = null
	contour_holder = null
	water_holder = null
	interf_holder = null
	links_holder = null
	osm_holder = null
	fresnel_group = null
	_rebuild_Side_cards(scene)
	_build_overlay(scene)
	_place_overlay()
	if (not keep_cam or ref_moved) and scene.has("camera"):
		apply_camera(scene["camera"])
		if orbit:
			_orbit_from_pose(scene["camera"])


func _apply_maps_update(msg: Dictionary) -> void:
	var prev_key := ""
	if heat_idx >= 0 and heat_idx < heat_layers.size():
		prev_key = str((heat_layers[heat_idx] as Dictionary).get("key", ""))
	heat_layers = msg.get("heat", [])
	_rebuild_heat_textures()
	if heat_touched:
		heat_idx = -1
		for i in range(heat_layers.size()):
			if str((heat_layers[i] as Dictionary).get("key", "")) == prev_key:
				heat_idx = i
				break
	else:
		var def_i := int(msg.get("default_heat", -1))
		heat_idx = def_i if (def_i >= 0 and def_i < heat_layers.size()) else -1
	_show_heat()
	var p_png := str(msg.get("plots_png", ""))
	if p_png != "" and plots_panel != null and plots_panel.has_meta("tex"):
		var pimg := Image.load_from_file(p_png)
		if pimg != null:
			var ptex := plots_panel.get_meta("tex") as TextureRect
			ptex.texture = ImageTexture.create_from_image(pimg)
			ptex.set_meta("aspect", float(pimg.get_width()) / maxf(float(pimg.get_height()), 1.0))
	if msg.has("interf"):
		_build_interf(msg.get("interf"))
	_refresh_legend()


# ---------------------------------------------------------------------------------------------- Panels & Legend
func _plain_card() -> StyleBoxFlat:
	var s := _card_style()
	s.bg_color = Color(0.05, 0.07, 0.10, 0.68)
	return s


func _label(text: String, size: int, color: Color) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_color", color)
	return l


func _header(text: String, box: Control, size: int = 11) -> Label:
	var l := _label("-  " + text.to_upper(), size, Color(0.30, 0.78, 1.0, 0.95))
	l.mouse_filter = Control.MOUSE_FILTER_STOP
	l.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	l.gui_input.connect(func(e: InputEvent) -> void:
		if e is InputEventMouseButton and e.pressed and e.button_index == MOUSE_BUTTON_LEFT:
			var closed := not bool(l.get_meta("closed", false))
			l.set_meta("closed", closed)
			l.text = ("+  " if closed else "-  ") + text.to_upper()
			var after := false
			for c in box.get_children():
				if c == l:
					after = true
				elif after and c is Control:
					(c as Control).visible = not closed
	)
	return l


func _build_panels(scene: Dictionary) -> void:
	var layer := CanvasLayer.new()
	layer.name = "PanelsLayer"
	add_child(layer)
	left_column = VBoxContainer.new()
	left_column.position = Vector2(14, 78)
	left_column.add_theme_constant_override("separation", 8)
	layer.add_child(left_column)
	_build_layers()
	_build_contrib(scene.get("contrib", {}))
	link_panel = PanelContainer.new()
	link_panel.add_theme_stylebox_override("panel", _plain_card())
	link_panel.visible = false
	left_column.add_child(link_panel)

	plots_panel = PanelContainer.new()
	plots_panel.add_theme_stylebox_override("panel", _plain_card())
	var ptex := TextureRect.new()
	ptex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	ptex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	ptex.set_meta("aspect", 4.5)
	var pbox := VBoxContainer.new()
	pbox.add_theme_constant_override("separation", 4)
	plots_panel.add_child(pbox)
	pbox.add_child(_header("Engine plots", pbox))
	pbox.add_child(ptex)
	plots_panel.set_meta("tex", ptex)
	plots_panel.visible = false
	layer.add_child(plots_panel)
	if _png_path(scene.get("plots_png")) != "":
		var pimg := Image.load_from_file(_png_path(scene.get("plots_png")))
		if pimg != null:
			ptex.texture = ImageTexture.create_from_image(pimg)
			ptex.set_meta("aspect", float(pimg.get_width()) / maxf(float(pimg.get_height()), 1.0))

	legend_panel = PanelContainer.new()
	legend_panel.add_theme_stylebox_override("panel", _plain_card())
	legend_panel.visible = false
	layer.add_child(legend_panel)

	readout_panel = PanelContainer.new()
	readout_panel.add_theme_stylebox_override("panel", _plain_card())
	readout_panel.visible = false
	readout_label = _label("", 11, Color(0.95, 0.97, 1.0, 0.96))
	readout_panel.add_child(readout_label)
	layer.add_child(readout_panel)

	link_card_data = scene.get("links", [])
	heat_layers = scene.get("heat", [])
	lobe_meta = scene.get("lobe_legend", {}) if scene.get("lobe_legend") != null else {}


func _rebuild_Side_cards(scene: Dictionary) -> void:
	link_card_data = scene.get("links", [])
	lobe_meta = scene.get("lobe_legend", {}) if scene.get("lobe_legend") != null else {}
	if link_panel != null:
		link_panel.visible = false
	var prev_key := ""
	if heat_idx >= 0 and heat_idx < heat_layers.size():
		prev_key = str((heat_layers[heat_idx] as Dictionary).get("key", ""))
	heat_layers = scene.get("heat", [])
	if heat_touched:
		heat_idx = -1
		for i in range(heat_layers.size()):
			if str((heat_layers[i] as Dictionary).get("key", "")) == prev_key:
				heat_idx = i
				break
	else:
		var def_i := int(scene.get("default_heat", -1))
		heat_idx = def_i if (def_i >= 0 and def_i < heat_layers.size()) else -1
	if _png_path(scene.get("plots_png")) != "" and plots_panel != null and plots_panel.has_meta("tex"):
		var pimg := Image.load_from_file(_png_path(scene.get("plots_png")))
		if pimg != null:
			var ptex := plots_panel.get_meta("tex") as TextureRect
			ptex.texture = ImageTexture.create_from_image(pimg)
			ptex.set_meta("aspect", float(pimg.get_width()) / maxf(float(pimg.get_height()), 1.0))


func _build_layers() -> void:
	var panel := PanelContainer.new()
	layers_panel = panel
	panel.add_theme_stylebox_override("panel", _plain_card())
	left_column.add_child(panel)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 1)
	panel.add_child(box)
	box.add_child(_header("Layers", box))
	for item in [
		["lyr_bs", "Base stations"],
		["lyr_topology", "Cells and sector wedges"],
		["lyr_boresight", "Beam cones and boresight"],
		["lyr_ues", "User equipment"],
		["lyr_beams", "Snapshot beams"],
		["lyr_lobes", "Antenna gain lobes (3D)"],
		["lyr_links", "Serving links (SNR)"],
		["lyr_interf", "Interference paths to victim"],
		["lyr_victim", "Victim / earth station"],
		["lyr_sat", "Space station / constellation"],
		["lyr_footprint", "Satellite footprint"],
		["fresnel", "First Fresnel zones"],
	]:
		var cb := CheckBox.new()
		var key := str(item[0])
		cb.text = str(item[1])
		cb.button_pressed = bool(layer_state.get(key, true))
		cb.add_theme_font_size_override("font_size", 12)
		cb.toggled.connect(func(on: bool) -> void: _set_layer(key, on))
		box.add_child(cb)
		layer_checks[key] = cb


func _set_layer(key: String, on: bool) -> void:
	layer_state[key] = on
	if key == "fresnel":
		fresnel_on = on
		if on and ground_ok and tileset != null:
			_check_fresnel_obstruction()
		if fresnel_group != null:
			fresnel_group.visible = fresnel_on and orbit_range < 12000.0
		return
	if key == "lyr_env":
		_sync_osm_visibility()
		return
	for n in get_tree().get_nodes_in_group(key):
		if n is Node3D:
			(n as Node3D).visible = on
	if key in ["lyr_lobes", "lyr_interf"]:
		_refresh_legend()


func _apply_all_layer_states() -> void:
	for key in layer_state.keys():
		_set_layer(str(key), bool(layer_state[key]))


func _build_contrib(data: Dictionary) -> void:
	if data.is_empty():
		return
	contrib_panel = PanelContainer.new()
	contrib_panel.add_theme_stylebox_override("panel", _plain_card())
	left_column.add_child(contrib_panel)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 3)
	contrib_panel.add_child(box)
	box.add_child(_header(str(data.get("title", "Interference")), box))
	var peak := 1.0
	for r in data.get("rows", []):
		peak = maxf(peak, float(r[1]))
	for r in data.get("rows", []):
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 6)
		var name_l := _label(str(r[0]), 11, Color(0.62, 0.70, 0.80, 0.95))
		name_l.custom_minimum_size = Vector2(44, 0)
		row.add_child(name_l)
		var bar := ColorRect.new()
		bar.color = Color(0.30, 0.78, 1.0, 0.9).lerp(Color(1.0, 0.55, 0.20, 0.95), float(r[1]) / peak)
		bar.custom_minimum_size = Vector2(130.0 * float(r[1]) / peak + 2.0, 8)
		var holder := Control.new()
		holder.custom_minimum_size = Vector2(134, 8)
		holder.add_child(bar)
		row.add_child(holder)
		row.add_child(_label("%.1f %%" % float(r[1]), 11, Color(0.95, 0.97, 1.0, 1.0)))
		box.add_child(row)
	if data.get("inr_db") != null:
		box.add_child(_label("Total I/N at the victim: %+.1f dB" % float(data["inr_db"]), 11, Color(0.95, 0.97, 1.0, 1.0)))


# ---------------------------------------------------------------------------------------------- Heat Map & Hover Readout
func _build_heat() -> void:
	if heat_layers.is_empty():
		return
	var quad := QuadMesh.new()
	quad.size = Vector2(1000.0, 1000.0)
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	# Draped over the 3D tiles like a CesiumJS classification: buildings no longer punch holes in the map.
	# Lowest priority so links, labels and cones still draw on top of it.
	mat.no_depth_test = true
	mat.render_priority = -20
	quad.material = mat
	heat_node = MeshInstance3D.new()
	heat_node.name = "HeatMap"
	heat_node.mesh = quad
	heat_node.position = Vector3(0, 0, 3.5)
	heat_node.visible = false
	heat_node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	overlay.add_child(heat_node)
	_rebuild_heat_textures()


func _rebuild_heat_textures() -> void:
	heat_textures.clear()
	for L in heat_layers:
		var img := Image.load_from_file(str((L as Dictionary)["png"]))
		heat_textures.append(ImageTexture.create_from_image(img) if img != null else null)


func _cycle_heat() -> void:
	if heat_layers.is_empty():
		return
	heat_touched = true
	heat_idx += 1
	if heat_idx >= heat_layers.size():
		heat_idx = -1
	_show_heat()


func _show_heat() -> void:
	if heat_node == null and not heat_layers.is_empty() and overlay != null:
		_build_heat()
	if heat_node != null:
		heat_node.visible = heat_idx >= 0 and heat_idx < heat_layers.size()
	if heat_idx >= 0 and heat_idx < heat_layers.size() and heat_node != null:
		var L: Dictionary = heat_layers[heat_idx]
		var sx := float(L.get("size_x_m", float(L.get("half_m", 500.0)) * 2.0))
		var sy := float(L.get("size_y_m", float(L.get("half_m", 500.0)) * 2.0))
		var cx := float(L.get("cx_m", 0.0))
		var cy := float(L.get("cy_m", 0.0))
		var qm := heat_node.mesh as QuadMesh
		qm.size = Vector2(sx, sy)
		heat_node.position = Vector3(cx, cy, 3.5)
		if heat_idx < heat_textures.size():
			(qm.material as StandardMaterial3D).albedo_texture = heat_textures[heat_idx]
	else:
		if readout_panel != null:
			readout_panel.visible = false
	_refresh_legend()


func _refresh_legend() -> void:
	if legend_panel == null:
		return
	for c in legend_panel.get_children():
		c.queue_free()
	var bars: Array = []
	if heat_idx >= 0 and heat_idx < heat_layers.size():
		bars.append(heat_layers[heat_idx])
	if bool(layer_state.get("lyr_interf", false)) and not interf_meta.is_empty():
		bars.append(interf_meta)
	if bool(layer_state.get("lyr_lobes", false)) and not lobe_meta.is_empty():
		var jet_stops := ["#0000ff", "#00ffff", "#7fff7f", "#ffff00", "#ff0000"]
		bars.append({"title": lobe_meta.get("title", "Antenna gain"), "unit": lobe_meta.get("unit", "dBi"),
			"vmin": lobe_meta.get("vmin", -20.0), "vmax": lobe_meta.get("vmax", 20.0), "stops": jet_stops})
	legend_panel.visible = legend_in_view and not bars.is_empty()
	if not legend_panel.visible:
		return
	var outer := VBoxContainer.new()
	outer.add_theme_constant_override("separation", 6)
	legend_panel.add_child(outer)
	for b in bars:
		var L: Dictionary = b
		var box := VBoxContainer.new()
		box.add_theme_constant_override("separation", 2)
		outer.add_child(box)
		box.add_child(_label(str(L.get("title", "")), 11, Color(0.30, 0.78, 1.0, 0.95)))
		var grad := Gradient.new()
		var stops: Array = L.get("stops", ["#440154", "#21918c", "#fde725"])
		var offs := PackedFloat32Array()
		var cols := PackedColorArray()
		for i in range(stops.size()):
			offs.append(float(i) / maxf(float(stops.size() - 1), 1.0))
			cols.append(Color(str(stops[i])))
		grad.offsets = offs
		grad.colors = cols
		var gt := GradientTexture1D.new()
		gt.gradient = grad
		gt.width = 220
		var tr := TextureRect.new()
		tr.texture = gt
		tr.custom_minimum_size = Vector2(220, 10)
		tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		box.add_child(tr)
		var ends := HBoxContainer.new()
		var lo_l := _label("%.1f" % float(L.get("vmin", 0.0)), 11, Color(0.95, 0.97, 1.0, 1.0))
		var unit_l := _label(str(L.get("unit", "")), 11, Color(0.62, 0.70, 0.80, 0.95))
		unit_l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		unit_l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		var hi_l := _label("%.1f" % float(L.get("vmax", 1.0)), 11, Color(0.95, 0.97, 1.0, 1.0))
		ends.add_child(lo_l)
		ends.add_child(unit_l)
		ends.add_child(hi_l)
		box.add_child(ends)


func _update_heat_readout(screen_pos: Vector2) -> void:
	if readout_panel == null:
		return
	if heat_idx < 0 or heat_idx >= heat_layers.size() or heat_node == null or not heat_node.visible:
		readout_panel.visible = false
		return
	var L: Dictionary = heat_layers[heat_idx]
	if not L.has("values") or not L.has("west"):
		readout_panel.visible = false
		return
	var gp = _ground_enu_at(screen_pos)
	if gp == null:
		readout_panel.visible = false
		return
	var lla := _enu_to_lla(gp as Vector3)
	var lat := float(lla["lat"])
	var lon := float(lla["lon"])
	var w := float(L["west"])
	var e := float(L["east"])
	var s := float(L["south"])
	var n_deg := float(L["north"])
	if e <= w or n_deg <= s:
		readout_panel.visible = false
		return
	var fx := (lon - w) / (e - w)
	var fy := (lat - s) / (n_deg - s)
	if fx < 0.0 or fx > 1.0 or fy < 0.0 or fy > 1.0:
		readout_panel.visible = false
		return
	var gn := int(L.get("n", 0))
	var vals: Array = L["values"]
	if gn < 2 or vals.size() != gn * gn:
		readout_panel.visible = false
		return
	var gx := fx * float(gn - 1)
	var gy := fy * float(gn - 1)
	var x0 := mini(gn - 2, maxi(0, int(floor(gx))))
	var y0 := mini(gn - 2, maxi(0, int(floor(gy))))
	var tx := gx - float(x0)
	var ty := gy - float(y0)
	var a0 := y0 * gn + x0
	var val := float(vals[a0]) * (1.0 - tx) * (1.0 - ty) \
		+ float(vals[a0 + 1]) * tx * (1.0 - ty) \
		+ float(vals[a0 + gn]) * (1.0 - tx) * ty \
		+ float(vals[a0 + gn + 1]) * tx * ty
	readout_label.text = "%s: %.1f %s\nlat %.4f   lon %.4f" % [str(L["title"]), val, str(L["unit"]), lat, lon]
	readout_panel.visible = true


# ---------------------------------------------------------------------------------------------- Engine Scene Builders
func _build_overlay(scene: Dictionary) -> void:
	sat_view_cfg = scene.get("sat_view", {}) if scene.get("sat_view") is Dictionary else {}
	sat_view_on = false
	ue_nodes.clear()
	ue_pos0.clear()
	link_meshes.clear()
	drape_items.clear()
	const_sat_nodes.clear()
	const_beam_nodes.clear()
	const_link_nodes.clear()
	selected_const_sat = -1

	for m in scene.get("models", []):
		var md: Dictionary = m
		var node := _load_glb(str(md["glb"]))
		if node == null:
			continue
		node.name = str(md.get("name", "model"))
		var grp := str(md.get("group", ""))
		if grp == "":
			grp = "lyr_lobes" if node.name.to_lower().find("lobe") >= 0 else "lyr_bs"
		node.add_to_group(grp)
		var s := float(md.get("scale", 1.0))
		node.transform = Transform3D(_basis(md["basis"]).scaled(Vector3(s, s, s)), _vec(md["enu"]))
		overlay.add_child(node)
		_reg_drape(node, "pos", node.position)

	for ibs in scene.get("indoor_bs", []):
		var bn := _point(ibs)
		bn.add_to_group("lyr_bs")
		overlay.add_child(bn)

	for seg in scene.get("segments", []):
		var sn := _segment(seg)
		sn.add_to_group("lyr_beams")
		overlay.add_child(sn)
		_reg_drape(sn, "axis", _vec(seg["a"]), _vec(seg["b"]))

	for p in scene.get("points", []):
		var pd: Dictionary = p
		var pn := _point(pd)
		var is_sched := str(pd.get("name", "")).begins_with("Scheduled UE")
		pn.add_to_group("lyr_beams" if is_sched else "lyr_ues")
		overlay.add_child(pn)
		if is_sched:
			_reg_drape(pn, "pos", pn.position)   # UE nodes are placed by _place_ues (snapshot playback too)
		if not is_sched:
			ue_nodes.append(pn)
			ue_pos0.append(pn.position)

	for cn in scene.get("cones", []):
		var cnode := _build_beam_cone(cn)
		cnode.add_to_group("lyr_boresight")
		overlay.add_child(cnode)
		_reg_drape(cnode, "axis", _vec(cn["a"]), _vec(cn["b"]))

	for bld in scene.get("buildings", []):
		var bnode := _build_indoor_building(bld)
		bnode.add_to_group("lyr_buildings")
		overlay.add_child(bnode)

	if scene.get("ntn") != null and typeof(scene["ntn"]) == TYPE_DICTIONARY:
		_build_ntn(scene["ntn"])

	if scene.get("d2d") != null and typeof(scene["d2d"]) == TYPE_DICTIONARY:
		_build_d2d(scene["d2d"])

	for cb in scene.get("constellations", []):
		_build_constellation(cb)

	if scene.get("country") != null and typeof(scene["country"]) == TYPE_DICTIONARY:
		_build_country(scene["country"])

	for sb in scene.get("systems", []):
		_build_system_block(sb)

	_build_snr_links(scene.get("links", []))
	_build_interf(scene.get("interf"))

	fresnel_group = Node3D.new()
	fresnel_group.name = "FresnelZones"
	overlay.add_child(fresnel_group)
	for f in scene.get("fresnel", []):
		var fh := _fresnel(f)
		fresnel_group.add_child(fh)
		_reg_drape(fh, "fresnel", _vec(f["a"]), _vec(f["b"]))
	_set_fresnel_exaggeration(fresnel_exag)

	_build_ground(scene.get("ground", {}))
	_build_borders(scene.get("borders", []))
	_build_grid_and_cities(scene.get("graticule", []), scene.get("cities", []))
	_build_osm_and_hydro(scene.get("osm", {}))
	_build_water(scene.get("water", []))
	_build_contour(scene.get("contour"), false)
	if bool(scene.get("center_pin", false)):
		_build_center_pin()

	snap_data = scene.get("snapshots") if typeof(scene.get("snapshots")) == TYPE_DICTIONARY else {}
	if not heat_layers.is_empty():
		_build_heat()
		_show_heat()
	_apply_all_layer_states()


func _build_beam_cone(c: Dictionary) -> Node3D:
	var a := _vec(c["a"])
	var b := _vec(c["b"])
	var col := _color(c["rgba"])
	var length := a.distance_to(b)
	var holder := Node3D.new()
	if length < 0.2:
		return holder
	holder.transform = Transform3D(_basis_y_to((b - a).normalized()), a)
	# Crisp boresight line
	var axis := CylinderMesh.new()
	axis.top_radius = maxf(0.18, length * 0.0025)
	axis.bottom_radius = axis.top_radius
	axis.height = length
	axis.radial_segments = 6
	axis.material = _glow_material(col, 0.82)
	var ami := MeshInstance3D.new()
	ami.mesh = axis
	ami.position = Vector3(0, length * 0.5, 0)
	ami.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	holder.add_child(ami)
	# Subtle translucent 3D beam cone
	var cone := CylinderMesh.new()
	cone.bottom_radius = 0.05
	cone.top_radius = maxf(0.4, float(c.get("base_r", length * 0.2)))
	cone.height = length
	cone.radial_segments = 20
	cone.cap_top = false
	cone.cap_bottom = false
	var cmat := StandardMaterial3D.new()
	cmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	cmat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	cmat.cull_mode = BaseMaterial3D.CULL_DISABLED
	cmat.albedo_color = Color(col.r, col.g, col.b, 0.08)
	cone.material = cmat
	var cmi := MeshInstance3D.new()
	cmi.mesh = cone
	cmi.position = Vector3(0, length * 0.5, 0)
	cmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	holder.add_child(cmi)
	return holder


func _build_indoor_building(b: Dictionary) -> Node3D:
	var holder := Node3D.new()
	var sz := _vec(b["size"])
	var ctr := _vec(b["center"])
	var box := BoxMesh.new()
	box.size = sz
	var mat := StandardMaterial3D.new()
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.albedo_color = Color(0.831, 0.647, 0.455, 0.34)
	mat.roughness = 0.85
	box.material = mat
	var bmi := MeshInstance3D.new()
	bmi.mesh = box
	bmi.position = ctr
	holder.add_child(bmi)
	var corners: Array = b.get("corners", [])
	var floors: Array = [0.0, sz.z] + (b.get("floors", []) as Array)
	for fz in floors:
		var ring: Array = []
		for xy in corners:
			ring.append([float(xy[0]), float(xy[1]), float(fz)])
		if ring.size() >= 2:
			holder.add_child(_line3d(ring, Color(0.541, 0.427, 0.231, 0.65)))
	return holder


func _build_ntn(ntn: Dictionary) -> void:
	for ap in ntn.get("anchors", []):
		var pt := _point({"name": "NTN anchor", "enu": ap, "rgba": [0.69, 0.745, 0.773, 1.0], "radius_m": 4.0})
		pt.add_to_group("lyr_bs")
		overlay.add_child(pt)
	var sat_enu: Array = ntn["sat_enu"]
	var gnd: Array = ntn["ground_below"]
	var sat_pt := _point({"name": "NTN SAT", "enu": sat_enu, "rgba": [1.0, 0.09, 0.267, 1.0],
		"radius_m": float(ntn.get("sat_radius_m", 60.0))})
	sat_pt.add_to_group("lyr_sat")
	overlay.add_child(sat_pt)
	var proj := _line3d([gnd, sat_enu], Color(0.0, 0.898, 1.0, 0.7))
	proj.add_to_group("lyr_sat")
	overlay.add_child(proj)
	var slant := _dashed_line3d([[0.0, 0.0, 0.0], sat_enu], Color(0.412, 0.941, 0.682, 0.9), 28)
	slant.add_to_group("lyr_sat")
	overlay.add_child(slant)
	var lbl := _label3d(str(ntn.get("label", "SAT")), _vec(sat_enu), Color(1.0, 0.09, 0.267, 1.0), 18)
	lbl.add_to_group("lyr_sat")
	overlay.add_child(lbl)


func _build_d2d(d2d: Dictionary) -> void:
	var devs: Array = d2d.get("devices", [])
	var pts: Array = []
	for dv in devs:
		var d: Dictionary = dv
		var p := _point({"name": str(d["label"]), "enu": d["enu"], "rgba": d["rgba"], "radius_m": 2.4})
		p.add_to_group("lyr_victim")
		overlay.add_child(p)
		var lbl := _label3d(str(d["label"]), _vec(d["enu"]) + Vector3(0, 0, 4.0), _color(d["rgba"]), 16)
		lbl.add_to_group("lyr_victim")
		overlay.add_child(lbl)
		pts.append(d["enu"])
	if pts.size() >= 2:
		var ln := _dashed_line3d(pts, Color(1.0, 0.671, 0.0, 0.9), 18)
		ln.add_to_group("lyr_victim")
		overlay.add_child(ln)


func _build_constellation(c: Dictionary) -> void:
	for s in c.get("satellites", []):
		var sd: Dictionary = s
		var sp := _point({"name": "SAT %d" % (int(sd["sat"]) + 1), "enu": sd["enu"],
			"rgba": sd["rgba"], "radius_m": float(sd.get("radius_m", 120.0))})
		sp.set_meta("sat_idx", int(sd["sat"]))
		sp.add_to_group("lyr_sat")
		overlay.add_child(sp)
		const_sat_nodes.append(sp)
	for lb in c.get("labels", []):
		var lbd: Dictionary = lb
		var l := _label3d(str(lbd["text"]), _vec(lbd["enu"]), _color(lbd["rgba"]), 15)
		l.add_to_group("lyr_sat")
		overlay.add_child(l)
	for bm in c.get("beams", []):
		var bd: Dictionary = bm
		var rgb: Array = bd["rgb"]
		var col := Color(float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
		var ring: Array = bd["ring"]
		var bholder := Node3D.new()
		bholder.set_meta("sat_idx", int(bd["sat"]))
		bholder.set_meta("rgb", col)
		bholder.add_to_group("lyr_footprint")
		bholder.add_child(_line3d(ring, Color(col.r, col.g, col.b, 0.8)))
		bholder.add_child(_fan3d(ring, Color(col.r, col.g, col.b, 0.16), false))
		overlay.add_child(bholder)
		const_beam_nodes.append(bholder)
	for u in c.get("ues", []):
		var up := _point({"name": "Constellation UE", "enu": u, "rgba": [0.937, 0.325, 0.314, 0.95], "radius_m": 60.0})
		up.add_to_group("lyr_ues")
		overlay.add_child(up)
	for lk in c.get("links", []):
		var lkd: Dictionary = lk
		var ln := _dashed_line3d([lkd["a"], lkd["b"]], _color(lkd["rgba"]), 16)
		ln.set_meta("sat_idx", int(lkd["sat"]))
		ln.add_to_group("lyr_links")
		overlay.add_child(ln)
		const_link_nodes.append(ln)


func _pick_constellation_sat(screen_pos: Vector2) -> bool:
	if const_sat_nodes.is_empty():
		return false
	var best_idx := -1
	var best_d := 18.0
	for n in const_sat_nodes:
		var nd := n as Node3D
		var wp := nd.global_position
		if cam.is_position_behind(wp):
			continue
		var d := screen_pos.distance_to(cam.unproject_position(wp))
		if d < best_d:
			best_d = d
			best_idx = int(nd.get_meta("sat_idx", -1))
	if best_idx < 0:
		return false
	_select_const_sat(-1 if selected_const_sat == best_idx else best_idx)
	return true


func _select_const_sat(k: int) -> void:
	selected_const_sat = k
	for b in const_beam_nodes:
		var bn := b as Node3D
		var s := int(bn.get_meta("sat_idx", -1))
		bn.visible = bool(layer_state.get("lyr_footprint", true)) and (k < 0 or s == k)
	for l in const_link_nodes:
		var ln := l as Node3D
		var s := int(ln.get_meta("sat_idx", -1))
		ln.visible = (bool(layer_state.get("lyr_links", false)) or k >= 0) and (k < 0 or s == k)


func _build_country(c: Dictionary) -> void:
	var R := float(c.get("cell_r", 1000.0))
	var dot_r := clampf(R * 0.08, 12.0, 2500.0)
	for pt in c.get("sites", []):
		var sp := _point({"name": "Country BS", "enu": pt, "rgba": [0.31, 0.765, 0.969, 1.0], "radius_m": dot_r})
		sp.add_to_group("lyr_bs")
		overlay.add_child(sp)
	var holder := Node3D.new()
	holder.add_to_group("lyr_topology")
	overlay.add_child(holder)
	var hex_c := Color("7986cb")
	var sec_c := Color("4fc3f7")
	for cell in c.get("cells", []):
		holder.add_child(_line3d(cell, Color(hex_c, 0.75)))
		holder.add_child(_fan3d(cell, Color(hex_c, 0.10), false))
	for wd in c.get("wedges", []):
		holder.add_child(_fan3d(wd, Color(sec_c, 0.14), true))
		holder.add_child(_line3d(wd, Color(sec_c, 0.6)))
	var ue_r := clampf(R * 0.04, 6.0, 1200.0)
	for u in c.get("ues", []):
		var up := _point({"name": "Country UE", "enu": u, "rgba": [0.937, 0.325, 0.314, 0.95], "radius_m": ue_r})
		up.add_to_group("lyr_ues")
		overlay.add_child(up)


func _build_system_block(sb: Dictionary) -> void:
	var kind := str(sb.get("kind", ""))
	if kind == "earth_station":
		var holder := Node3D.new()
		holder.name = "EarthStationVictim"
		holder.add_to_group("lyr_victim")
		overlay.add_child(holder)
		var mast: Array = sb.get("mast", [])
		if mast.size() >= 1:
			_reg_drape(holder, "shift", _vec(mast[0]))   # the whole station moves with the ground under its mast
		if mast.size() == 2:
			holder.add_child(_tube_between(_vec(mast[0]), _vec(mast[1]), 0.35, Color("90a4ae")))
		if sb.has("marker"):
			holder.add_child(_point(sb["marker"]))
		var ring: Array = sb.get("ring", [])
		if ring.size() > 3:
			var r_col := Color("00e5ff")
			holder.add_child(_ribbon(ring, 1.4, Color(r_col, 0.45)))
			holder.add_child(_fan(ring, Color(r_col, 0.06), false))
		if sb.has("cone"):
			holder.add_child(_build_beam_cone(sb["cone"]))
		for lb in sb.get("labels", []):
			var lbd: Dictionary = lb
			holder.add_child(_label3d(str(lbd["text"]), _vec(lbd["enu"]), _color(lbd["rgba"]), 16))
	elif kind == "space_station":
		var sholder := Node3D.new()
		sholder.name = "SpaceStation"
		sholder.add_to_group("lyr_sat")
		overlay.add_child(sholder)
		var sat_v := _vec(sb["sat_enu"])
		var nadir_v := _vec(sb["nadir_enu"])
		sholder.add_child(_point({"name": "Satellite", "enu": sb["sat_enu"],
			"rgba": [1.0, 0.09, 0.267, 1.0], "radius_m": float(sb.get("sat_radius_m", 200.0))}))
		sholder.add_child(_point({"name": "Nadir", "enu": sb["nadir_enu"],
			"rgba": [1.0, 0.09, 0.267, 1.0], "radius_m": maxf(30.0, float(sb.get("sat_radius_m", 200.0)) * 0.25)}))
		sholder.add_child(_dashed_line3d([sb["sat_enu"], sb["nadir_enu"]], Color(1.0, 0.09, 0.267, 0.8), 28))
		if sb.get("es_link") != null:
			var esl: Dictionary = sb["es_link"]
			sholder.add_child(_point({"name": "Earth Station", "enu": esl["es_enu"],
				"rgba": [0.0, 0.898, 1.0, 1.0], "radius_m": 15.0}))
			sholder.add_child(_line3d([esl["a"], esl["b"]], Color(1.0, 0.671, 0.0, 0.9)))
		if sb.get("centroid") != null:
			var cl: Dictionary = sb["centroid"]
			sholder.add_child(_dashed_line3d([cl["a"], cl["b"]], Color(1.0, 0.671, 0.0, 0.9), 24))
			sholder.add_child(_label3d(str(cl["label"]), _vec(cl["b"]), Color(1.0, 0.671, 0.0, 1.0), 15, 48.0))
		for lb in sb.get("labels", []):
			var lbd: Dictionary = lb
			sholder.add_child(_label3d(str(lbd["text"]), _vec(lbd["enu"]), _color(lbd["rgba"]), 16, float(lbd.get("offset_y", 0.0))))

		var fph := Node3D.new()
		fph.name = "SatelliteFootprint"
		fph.add_to_group("lyr_footprint")
		overlay.add_child(fph)
		if sb.get("boresight") != null:
			var bs_l: Dictionary = sb["boresight"]
			fph.add_child(_dashed_line3d([bs_l["a"], bs_l["b"]], Color(0.878, 0.251, 0.984, 0.9), 26))
		for sh in sb.get("shells", []):
			var sd: Dictionary = sh
			var rgb: Array = sd["rgb"]
			var col := Color(float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0)
			var ring: Array = sd["ring"]
			var is_main := bool(sd.get("main", false))
			fph.add_child(_line3d(ring, Color(col.r, col.g, col.b, 1.0 if is_main else 0.72)))
			fph.add_child(_fan3d(ring, Color(col.r, col.g, col.b, float(sd.get("fill_alpha", 0.16))), false))
			# Translucent 3D volume cone from satellite to ground ring
			fph.add_child(_volume_cone(sat_v, ring, Color(col.r, col.g, col.b, float(sd.get("cone_alpha", 0.05))),
				12 if is_main else 6, is_main))


func _volume_cone(apex: Vector3, ring: Array, col: Color, n_edges: int, main: bool) -> Node3D:
	var holder := Node3D.new()
	var step := maxi(1, int(round(float(ring.size()) / 40.0)))
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	for i in range(0, ring.size() - 1, step):
		var j := mini(i + step, ring.size() - 1)
		st.add_vertex(apex)
		st.add_vertex(_vec(ring[i]))
		st.add_vertex(_vec(ring[j]))
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.albedo_color = col
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	holder.add_child(mi)
	var estep := maxi(1, int(floor(float(ring.size()) / float(maxi(n_edges, 1)))))
	for i in range(0, ring.size() - 1, estep):
		holder.add_child(_line3d([[apex.x, apex.y, apex.z], ring[i]],
			Color(col.r, col.g, col.b, 0.55 if main else 0.22)))
	return holder


func _build_snr_links(links: Array) -> void:
	if links_holder != null:
		links_holder.queue_free()
	links_holder = Node3D.new()
	links_holder.name = "ServingLinks"
	links_holder.add_to_group("lyr_links")
	overlay.add_child(links_holder)
	link_meshes.clear()
	for lk in links:
		var d: Dictionary = lk
		var a := _vec(d["a"])
		var b := _vec(d["b"])
		var col := _color(d.get("rgba", [0.3, 0.85, 1.0, 0.9]))
		var mi := _tube_between(a, b, 0.35, col)
		links_holder.add_child(mi)
		link_meshes.append(mi)
	links_holder.visible = bool(layer_state.get("lyr_links", false))


func _build_interf(data: Variant) -> void:
	if interf_holder != null:
		interf_holder.queue_free()
		interf_holder = null
	interf_meta = {}
	if overlay == null or typeof(data) != TYPE_DICTIONARY or (data as Dictionary).is_empty():
		return
	var d: Dictionary = data
	interf_meta = d
	interf_holder = Node3D.new()
	interf_holder.name = "InterferencePaths"
	interf_holder.add_to_group("lyr_interf")
	overlay.add_child(interf_holder)
	for p in d.get("paths", []):
		var pd: Dictionary = p
		var col := _color(pd["rgba"])
		var a := _vec(pd["a"])
		var b := _vec(pd["b"])
		var ln := _line3d([pd["a"], pd["b"]], col)
		interf_holder.add_child(ln)
		_reg_drape(ln, "line", a, b)
		var ip := _point({"name": "BS %d interference" % int(pd.get("bs", 0)),
			"enu": [a.x, a.y, a.z], "rgba": [col.r, col.g, col.b, 1.0], "radius_m": 3.2})
		interf_holder.add_child(ip)
		_reg_drape(ip, "pos", a)
	interf_holder.visible = bool(layer_state.get("lyr_interf", false))


# ---------------------------------------------------------------------------------------------- Snapshots Playback
func _set_play(on: bool) -> void:
	var frames: Array = snap_data.get("frames", []) if typeof(snap_data) == TYPE_DICTIONARY else []
	if on and frames.is_empty():
		play_on = false
		return
	play_on = on
	play_accum = 0.0
	if not play_on:
		play_idx = 0
		_place_ues()
	else:
		_apply_snapshot_frame(play_idx)


func _step_snapshots(delta: float) -> void:
	play_accum += delta
	if play_accum < 0.9:
		return
	play_accum = 0.0
	var frames: Array = snap_data.get("frames", [])
	if frames.is_empty():
		return
	play_idx = (play_idx + 1) % frames.size()
	_apply_snapshot_frame(play_idx)


func _apply_snapshot_frame(idx: int) -> void:
	var frames: Array = snap_data.get("frames", [])
	var bs_xyz: Array = snap_data.get("bs_xyz", [])
	var ue_h := float(snap_data.get("ue_h", 1.5))
	if idx < 0 or idx >= frames.size():
		return
	var f: Dictionary = frames[idx]
	var fx: Array = f.get("x", [])
	var fy: Array = f.get("y", [])
	var fbs: Array = f.get("bs", [])
	var fsnr: Array = f.get("snr", [])
	for i in range(mini(ue_nodes.size(), fx.size())):
		(ue_nodes[i] as Node3D).position = _gz(Vector3(float(fx[i]), float(fy[i]), ue_h))
	for i in range(mini(link_meshes.size(), link_card_data.size())):
		var lk: Dictionary = link_card_data[i]
		var u_idx := int(lk.get("ue", -1))
		if u_idx < 0 or u_idx >= fx.size() or u_idx >= fbs.size():
			continue
		var b_idx := int(fbs[u_idx])
		if b_idx < 0 or b_idx >= bs_xyz.size():
			continue
		var b_pt := _gz(_vec(bs_xyz[b_idx]))
		var u_pt := _gz(Vector3(float(fx[u_idx]), float(fy[u_idx]), ue_h))
		var snr := float(fsnr[u_idx]) if u_idx < fsnr.size() else 10.0
		_reposition_tube(link_meshes[i] as MeshInstance3D, b_pt, u_pt, _jet_color((snr + 10.0) / 50.0, 0.92))


# ---------------------------------------------------------------------------------------------- Geography & Overlays
func _build_borders(borders: Array) -> void:
	if borders.is_empty():
		return
	var holder := Node3D.new()
	holder.name = "CountryBorders"
	holder.add_to_group("lyr_borders")
	overlay.add_child(holder)
	for b in borders:
		var bd: Dictionary = b
		var sel := bool(bd.get("selected", false))
		var col := Color("76ff03") if sel else Color(1.0, 1.0, 1.0, 0.45)
		holder.add_child(_line3d(bd["pts"], col))


func _build_grid_and_cities(grat: Array, cities: Array) -> void:
	var holder := Node3D.new()
	holder.name = "GraticuleAndCities"
	holder.add_to_group("lyr_grid")
	overlay.add_child(holder)
	for g in grat:
		var gd: Dictionary = g
		var col := Color(1.0, 1.0, 1.0, 0.18 if bool(gd.get("major", false)) else 0.09)
		holder.add_child(_line3d(gd["pts"], col))
	for c in cities:
		var cd: Dictionary = c
		var p := _vec(cd["enu"])
		holder.add_child(_label3d(str(cd["name"]), p, Color(1.0, 0.95, 0.75, 0.92), 14))
	holder.visible = bool(layer_state.get("lyr_grid", false))


func _build_osm_and_hydro(osm: Dictionary) -> void:
	if osm.is_empty():
		return
	osm_holder = Node3D.new()
	osm_holder.name = "OsmBuildingsAndTrees"
	osm_holder.add_to_group("lyr_env")
	overlay.add_child(osm_holder)

	for b in osm.get("buildings", []):
		var bd: Dictionary = b
		var ring: Array = bd["ring"]
		var h := float(bd.get("h", 8.0))
		var clean := bool(bd.get("clean", false))
		var col := Color("f4f5f6") if clean else Color(str(FACADE_HEX[absi(int(bd.get("id", 0))) % FACADE_HEX.size()]))
		osm_holder.add_child(_extruded_polygon(ring, h, col))

	var trees: Array = osm.get("trees", [])
	if not trees.is_empty():
		var crowns := MultiMesh.new()
		crowns.transform_format = MultiMesh.TRANSFORM_3D
		crowns.use_colors = true
		var sm := SphereMesh.new()
		sm.radius = 1.0
		sm.height = 2.2
		sm.radial_segments = 8
		sm.rings = 5
		var tmat := StandardMaterial3D.new()
		tmat.vertex_color_use_as_albedo = true
		tmat.roughness = 0.9
		sm.material = tmat
		crowns.mesh = sm
		crowns.instance_count = trees.size()
		for i in range(trees.size()):
			var t: Array = trees[i]
			var th := float(t[3])
			var cr := th * 0.38
			var pos := Vector3(float(t[0]), float(t[1]), float(t[2]) + th * 0.65)
			crowns.set_instance_transform(i, Transform3D(Basis().scaled(Vector3(cr, cr, cr * 1.15)), pos))
			crowns.set_instance_color(i, Color.from_hsv(0.30 + 0.05 * fmod(float(i) * 0.37, 1.0), 0.55, 0.42))
		var mmi := MultiMeshInstance3D.new()
		mmi.multimesh = crowns
		osm_holder.add_child(mmi)

	for rd in osm.get("roads", []):
		var rdd: Dictionary = rd
		osm_holder.add_child(_ribbon(rdd["pts"], float(rdd.get("w", 6.0)), Color(0.486, 0.51, 0.549, 0.85)))
	_sync_osm_visibility()

	var rivers: Array = osm.get("rivers", [])
	var lakes: Array = osm.get("lakes", [])
	if not rivers.is_empty() or not lakes.is_empty():
		var h_holder := Node3D.new()
		h_holder.name = "Hydro"
		h_holder.add_to_group("lyr_hydro")
		overlay.add_child(h_holder)
		var blue := Color("3aa0ff")
		for rv in rivers:
			h_holder.add_child(_ribbon(rv, 10.0, Color(blue, 0.85)))
		for lk in lakes:
			h_holder.add_child(_fan(lk, Color(blue, 0.32), false))


func _extruded_polygon(ring: Array, h: float, col: Color) -> MeshInstance3D:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var c := Vector3.ZERO
	for p in ring:
		c += _vec(p)
	c /= maxf(float(ring.size()), 1.0)
	var top_c := Vector3(c.x, c.y, c.z + h)
	for i in range(ring.size() - 1):
		var a0 := _vec(ring[i])
		var b0 := _vec(ring[i + 1])
		var a1 := Vector3(a0.x, a0.y, a0.z + h)
		var b1 := Vector3(b0.x, b0.y, b0.z + h)
		var n := (b0 - a0).cross(Vector3(0, 0, 1)).normalized()
		st.set_normal(n)
		for v in [a0, b0, b1, a0, b1, a1]:
			st.add_vertex(v)
		st.set_normal(Vector3(0, 0, 1))
		for v in [top_c, a1, b1]:
			st.add_vertex(v)
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	var mat := StandardMaterial3D.new()
	mat.albedo_color = col
	mat.roughness = 0.88
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mi.material_override = mat
	return mi


func _build_water(sites: Array) -> void:
	if water_holder != null:
		water_holder.queue_free()
		water_holder = null
	if overlay == null or sites.is_empty():
		return
	water_holder = Node3D.new()
	water_holder.name = "WaterWarnings"
	water_holder.add_to_group("lyr_water")
	overlay.add_child(water_holder)
	for s in sites:
		var sd: Dictionary = s
		var p := _vec(sd["enu"])
		water_holder.add_child(_point({"name": "Site on water", "enu": sd["enu"],
			"rgba": [1.0, 0.322, 0.322, 0.95], "radius_m": 6.0}))
		water_holder.add_child(_label3d("ON WATER (#%d)" % (int(sd.get("index", 0)) + 1),
			p + Vector3(0, 0, 10.0), Color("ff8a80"), 15))
	water_holder.visible = bool(layer_state.get("lyr_water", true))


func _build_contour(data: Variant, fly: bool) -> void:
	if contour_holder != null:
		contour_holder.queue_free()
		contour_holder = null
	if overlay == null or typeof(data) != TYPE_DICTIONARY or (data as Dictionary).is_empty():
		return
	var d: Dictionary = data
	contour_holder = Node3D.new()
	contour_holder.name = "ProtectionContour"
	contour_holder.add_to_group("lyr_contour")
	overlay.add_child(contour_holder)
	var rad := maxf(float(d.get("radius_m", 1000.0)), 200.0)
	var w := clampf(rad * 0.012, 3.0, 180.0)
	for c in d.get("curves", []):
		var cd: Dictionary = c
		var col := Color(str(cd.get("color", "#00e5ff")))
		var pts: Array = cd["pts"]
		contour_holder.add_child(_ribbon(pts, w, col))
		if bool(cd.get("fill", false)):
			contour_holder.add_child(_fan(pts, Color(col.r, col.g, col.b, 0.10), false))
	var ends: Array = d.get("ray_ends", [])
	if ends.size() > 2:
		contour_holder.add_child(_dashed_line3d(ends, Color(1.0, 1.0, 1.0, 0.55), 36))
	for v in d.get("violated", []):
		var vd: Dictionary = v
		var vcol := Color(str(vd.get("color", "#ff5252")))
		contour_holder.add_child(_point({"name": "Violated ray end", "enu": vd["enu"],
			"rgba": [vcol.r, vcol.g, vcol.b, 1.0], "radius_m": w * 1.4}))
	if d.has("station"):
		var st: Dictionary = d["station"]
		contour_holder.add_child(_point({"name": str(st.get("name", "Station")), "enu": st["enu"],
			"rgba": [0.0, 0.898, 1.0, 1.0], "radius_m": w * 1.6}))
		contour_holder.add_child(_label3d(str(st.get("name", "Station")),
			_vec(st["enu"]) + Vector3(0, 0, w * 3.0), Color.WHITE, 16))
	contour_holder.visible = bool(layer_state.get("lyr_contour", true))
	if fly and orbit and d.has("station"):
		var s_enu := _vec((d["station"] as Dictionary)["enu"])
		t_target = Vector3(s_enu.x, s_enu.y, 0.0)
		t_range = maxf(rad * 2.5, 800.0)
		t_pitch = 55.0


func _build_center_pin() -> void:
	var holder := Node3D.new()
	holder.name = "ScenarioCentre"
	holder.add_to_group("lyr_center")
	overlay.add_child(holder)
	holder.add_child(_point({"name": "Scenario centre", "enu": [0.0, 0.0, 3.0],
		"rgba": [0.31, 0.616, 0.871, 1.0], "radius_m": 2.4}))
	holder.add_child(_label3d("Scenario centre", Vector3(0, 0, 9.0), Color(0.85, 0.94, 1.0, 0.95), 14, 24.0))


# ---------------------------------------------------------------------------------------------- Ground & Primitives
func _ground_material(color: Color) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	m.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	m.cull_mode = BaseMaterial3D.CULL_DISABLED
	m.albedo_color = color
	m.render_priority = 1
	m.no_depth_test = true
	return m


func _ribbon(pts: Array, width: float, color: Color) -> MeshInstance3D:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	for i in range(pts.size() - 1):
		var a := _vec(pts[i])
		var b := _vec(pts[i + 1])
		var d := b - a
		d.z = 0.0
		if d.length() < 0.01:
			continue
		var n := Vector3(-d.y, d.x, 0.0).normalized() * width * 0.5
		for v in [a - n, a + n, b + n, a - n, b + n, b - n]:
			st.add_vertex(v)
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	mi.material_override = _ground_material(color)
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return mi


func _fan(pts: Array, color: Color, apex_first: bool) -> MeshInstance3D:
	var mi := _fan3d(pts, color, apex_first)
	mi.material_override = _ground_material(color)
	return mi


func _fan3d(pts: Array, color: Color, apex_first: bool) -> MeshInstance3D:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var c := Vector3.ZERO
	var first := 0
	if apex_first:
		c = _vec(pts[0])
		first = 1
	else:
		for p in pts:
			c += _vec(p)
		c /= maxf(float(pts.size()), 1.0)
	for i in range(first, pts.size() - 1):
		for v in [c, _vec(pts[i]), _vec(pts[i + 1])]:
			st.add_vertex(v)
	var mi := MeshInstance3D.new()
	mi.mesh = st.commit()
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.albedo_color = color
	# Flat ground fills (cells, sectors, footprints) are draped like CesiumJS ground primitives: relief and
	# buildings would otherwise punch holes in them. Drawn after the heat map (-20), before lines and labels.
	var flat := true
	for p in pts:
		if absf(_vec(p).z) > 50.0:
			flat = false
			break
	if flat:
		mat.no_depth_test = true
		mat.render_priority = -10
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return mi


func _line3d(pts: Array, color: Color) -> MeshInstance3D:
	var im := ImmediateMesh.new()
	if pts.size() >= 2:
		im.surface_begin(Mesh.PRIMITIVE_LINE_STRIP)
		for p in pts:
			im.surface_add_vertex(_vec(p))
		im.surface_end()
	var mi := MeshInstance3D.new()
	mi.mesh = im
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.albedo_color = color
	if color.a < 1.0:
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return mi


func _dashed_line3d(pts: Array, color: Color, segments: int = 20) -> MeshInstance3D:
	var im := ImmediateMesh.new()
	if pts.size() >= 2:
		im.surface_begin(Mesh.PRIMITIVE_LINES)
		for idx in range(pts.size() - 1):
			var a := _vec(pts[idx])
			var b := _vec(pts[idx + 1])
			var n := maxi(segments, 4)
			for k in range(n):
				var t0 := float(k) / float(n)
				var t1 := (float(k) + 0.55) / float(n)
				im.surface_add_vertex(a.lerp(b, t0))
				im.surface_add_vertex(a.lerp(b, minf(t1, 1.0)))
		im.surface_end()
	var mi := MeshInstance3D.new()
	mi.mesh = im
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.albedo_color = color
	if color.a < 1.0:
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mi.material_override = mat
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return mi


func _tube_between(a: Vector3, b: Vector3, radius: float, color: Color) -> MeshInstance3D:
	var mi := MeshInstance3D.new()
	var cyl := CylinderMesh.new()
	cyl.top_radius = radius
	cyl.bottom_radius = radius
	cyl.radial_segments = 6
	cyl.rings = 1
	mi.mesh = cyl
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_reposition_tube(mi, a, b, color)
	return mi


func _reposition_tube(mi: MeshInstance3D, a: Vector3, b: Vector3, color: Color) -> void:
	var d := maxf(a.distance_to(b), 0.05)
	var cyl := mi.mesh as CylinderMesh
	cyl.height = d
	cyl.material = _glow_material(color, color.a)
	var dir := (b - a) / d if a.distance_to(b) > 1e-4 else Vector3(0, 0, 1)
	mi.transform = Transform3D(_basis_y_to(dir), (a + b) * 0.5)


func _label3d(text: String, pos: Vector3, color: Color, font_px: int = 16, shift_px: float = 0.0) -> Label3D:
	## Labels keep their size on screen, so the shift is in pixels (positive = up): labels that sit on the same
	## point (satellite, nadir, scenario centre) are spread apart instead of printed over each other.
	var l := Label3D.new()
	l.offset = Vector2(0.0, -shift_px)
	l.text = text
	l.position = pos
	l.modulate = color
	l.outline_modulate = Color(0, 0, 0, 0.92)
	l.outline_size = 6
	l.font_size = font_px
	l.pixel_size = 0.0012
	l.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	l.fixed_size = true
	l.no_depth_test = true
	return l


func _build_ground(g: Dictionary) -> void:
	if g.is_empty():
		return
	var hex_col := Color("7986cb")
	var sec_col := Color("4fc3f7")
	var w := maxf(float(g.get("hex_r", 100.0)) * 0.02, 2.0)
	var holder := Node3D.new()
	holder.name = "GroundTopology"
	holder.add_to_group("lyr_topology")
	overlay.add_child(holder)
	for h in g.get("hex", []):
		var lifted: Array = []
		for p in h:
			lifted.append([float(p[0]), float(p[1]), 1.5])
		holder.add_child(_ribbon(lifted, w, Color(hex_col, 0.9)))
		holder.add_child(_fan(lifted, Color(hex_col, 0.07), false))
	for r in g.get("rings", []):
		var lifted_r: Array = []
		for p in r:
			lifted_r.append([float(p[0]), float(p[1]), 1.5])
		holder.add_child(_ribbon(lifted_r, w, Color(Color("4fc3f7"), 0.85)))
	for wd in g.get("wedges", []):
		holder.add_child(_fan3d(wd, Color(sec_col, 0.10), true))
		holder.add_child(_line3d(wd, Color(sec_col, 0.45)))


func _pick_link(pos: Vector2) -> void:
	if link_card_data.is_empty() or link_panel == null:
		return
	var best := -1
	var best_d := 14.0
	for i in range(link_card_data.size()):
		var lk: Dictionary = link_card_data[i]
		var pa := overlay.to_global(_gz(_vec(lk["a"])))
		var pb := overlay.to_global(_gz(_vec(lk["b"])))
		if cam.is_position_behind(pa) or cam.is_position_behind(pb):
			continue
		var sa := cam.unproject_position(pa)
		var sb := cam.unproject_position(pb)
		var seg := sb - sa
		var t := 0.0 if seg.length_squared() < 1e-6 else clampf((pos - sa).dot(seg) / seg.length_squared(), 0.0, 1.0)
		var d := pos.distance_to(sa + seg * t)
		if d < best_d:
			best_d = d
			best = i
	if best < 0:
		link_panel.visible = false
		if link_mark != null:
			link_mark.visible = false
		return
	var lk2: Dictionary = link_card_data[best]
	for c in link_panel.get_children():
		c.queue_free()
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 2)
	link_panel.add_child(box)
	box.add_child(_header("Link  " + str(lk2["name"]), box))
	for row in lk2["rows"]:
		var h := HBoxContainer.new()
		var k := _label(str(row[0]), 12, Color(0.62, 0.70, 0.80, 0.95))
		k.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		h.add_child(k)
		h.add_child(_label(str(row[1]), 12, Color(0.95, 0.97, 1.0, 1.0)))
		box.add_child(h)
	link_panel.visible = true
	var a := _gz(_vec(lk2["a"]))
	var b := _gz(_vec(lk2["b"]))
	if link_mark == null:
		link_mark = MeshInstance3D.new()
		link_mark.name = "SelectedLink"
		overlay.add_child(link_mark)
	var cyl := CylinderMesh.new()
	cyl.top_radius = 1.1
	cyl.bottom_radius = 1.1
	cyl.height = maxf(a.distance_to(b), 0.1)
	cyl.radial_segments = 8
	cyl.material = _glow_material(Color(1.0, 0.95, 0.3), 0.95)
	link_mark.mesh = cyl
	link_mark.transform = Transform3D(_basis_y_to((b - a).normalized()), (a + b) * 0.5)
	link_mark.visible = true


func _style_tiles() -> void:
	for ti in range(tilesets.size()):
		var meshes: Array = []
		_collect_meshes(tilesets[ti], meshes)
		var terrain := (basemap != "photo") and (ti == 0)
		if terrain:
			continue   # terrain keeps the plugin material: it carries the draped raster imagery
		for mi in meshes:
			var m := mi as MeshInstance3D
			if m.has_meta("sharc_styled"):
				continue
			m.set_meta("sharc_styled", true)
			var mat := StandardMaterial3D.new()
			mat.roughness = 0.95
			mat.albedo_color = Color(0.50, 0.58, 0.38) if terrain else Color(0.90, 0.88, 0.84)
			m.material_override = mat


# ---------------------------------------------------------------------------------------------- Specs Card & Context Menu
func _build_specs(sections: Array) -> void:
	if sections.is_empty():
		return
	var layer := CanvasLayer.new()
	layer.name = "SpecsLayer"
	add_child(layer)
	specs_panel = PanelContainer.new()
	specs_panel.add_theme_stylebox_override("panel", _card_style())
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 3)
	specs_panel.add_child(box)
	layer.add_child(specs_panel)
	for sec in sections:
		var sd: Dictionary = sec
		var sec_box := VBoxContainer.new()
		sec_box.add_theme_constant_override("separation", 3)
		box.add_child(sec_box)
		sec_box.add_child(_header(str(sd["title"]), sec_box))
		var grid := GridContainer.new()
		grid.columns = 2
		grid.add_theme_constant_override("h_separation", 18)
		grid.add_theme_constant_override("v_separation", 1)
		for row in sd["rows"]:
			var k := _label(str(row[0]), 12, Color(0.62, 0.70, 0.80, 0.95))
			var v := _label(str(row[1]), 12, Color(0.95, 0.97, 1.0, 1.0))
			v.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
			v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			grid.add_child(k)
			grid.add_child(v)
		sec_box.add_child(grid)


func _build_menu() -> void:
	get_viewport().gui_embed_subwindows = true
	menu = PopupMenu.new()
	menu.name = "ContextMenu"
	var maps := PopupMenu.new()
	maps.name = "BaseMap"
	var i := 0
	for key in BASEMAPS:
		maps.add_radio_check_item(str(BASEMAPS[key]["title"]), i)
		maps.set_item_metadata(i, key)
		i += 1
	maps.id_pressed.connect(func(id: int) -> void: _set_basemap(str(maps.get_item_metadata(maps.get_item_index(id))), photo_asset_id))
	menu.add_child(maps)
	menu.add_item("coords", 20)
	menu.set_item_disabled(menu.get_item_index(20), true)
	menu.add_item("Place scenario here", 21)
	menu.add_item("Copy coordinates", 22)
	menu.add_item("Zoom here", 23)
	menu.add_separator()
	menu.add_item("Reset view  (R)", 1)
	menu.add_item("Top-down / 3D  (T)", 11)
	menu.add_check_item("Satellite view  (V)", 13)
	menu.add_check_item("Street view", 12)
	menu.add_check_item("Cinematic orbit  (C)", 2)
	menu.add_separator()
	menu.add_check_item("First Fresnel zones  (L)", 3)
	menu.add_item("Fresnel scale: next  (F)", 4)
	menu.add_item("Ground heat map: next  (Y)", 8)
	menu.add_submenu_node_item("Base map  (M)", maps)
	menu.add_separator()
	menu.add_item("Save screenshot  (P)", 6)
	menu.add_check_item("Navigation help  (H)", 7)
	menu.id_pressed.connect(_on_menu)
	add_child(menu)


func _open_menu(at: Vector2) -> void:
	var gp = _ground_enu_at(at)
	if gp != null:
		var lla := _enu_to_lla(gp as Vector3)
		rmb_context_lla = {"lat": lla["lat"], "lon": lla["lon"], "enu": gp}
		menu.set_item_text(menu.get_item_index(20), "%.5f, %.5f" % [float(lla["lat"]), float(lla["lon"])])
	else:
		rmb_context_lla = {}
		menu.set_item_text(menu.get_item_index(20), "No ground under cursor")
	for id in [21, 22, 23]:
		menu.set_item_disabled(menu.get_item_index(id), rmb_context_lla.is_empty())
	menu.set_item_checked(menu.get_item_index(12), street_on)
	menu.set_item_checked(menu.get_item_index(13), sat_view_on)
	menu.set_item_disabled(menu.get_item_index(13), sat_view_cfg.is_empty())
	menu.set_item_checked(menu.get_item_index(2), cine)
	menu.set_item_checked(menu.get_item_index(3), fresnel_on)
	menu.set_item_checked(menu.get_item_index(7), help_open)
	var maps := menu.get_node("BaseMap") as PopupMenu
	for n in range(maps.item_count):
		maps.set_item_checked(n, str(maps.get_item_metadata(n)) == basemap)
	menu.position = Vector2i(at)
	menu.popup()


func _on_menu(id: int) -> void:
	match id:
		21:
			if not rmb_context_lla.is_empty():
				_send_event({"type": "place_center", "lat": rmb_context_lla["lat"], "lon": rmb_context_lla["lon"]})
		22:
			if not rmb_context_lla.is_empty():
				DisplayServer.clipboard_set("%.6f, %.6f" % [float(rmb_context_lla["lat"]), float(rmb_context_lla["lon"])])
		23:
			if not rmb_context_lla.is_empty():
				var e := rmb_context_lla["enu"] as Vector3
				t_target = Vector3(e.x, e.y, 0.0)
				t_range = maxf(t_range * 0.35, 120.0)
		1: _reset_view()
		11: _toggle_2d_mode()
		12: _set_street(not street_on)
		13: _frame_satellite()
		2:
			cine = not cine
			cine_t = 0.0
		3: _set_layer("fresnel", not fresnel_on)
		4: _cycle_fresnel()
		8: _cycle_heat()
		6: _save_screenshot()
		7:
			help_open = not help_open
			hud_help_until_ms = 0
			_update_hud()


func _reset_view() -> void:
	if street_on:
		_set_street(false)
	if orbit_home.is_empty():
		return
	cine = false
	mode_2d = false
	sat_view_on = false
	t_target = orbit_home["t"]
	t_range = orbit_home["r"]
	t_heading = orbit_home["h"]
	t_pitch = orbit_home["p"]


func _frame_satellite() -> void:
	# Orbital "satellite view" (CesiumJS frameScene with satellites): ground network and satellites in one frame.
	# Pressing it again returns to the home (ground) view.
	if sat_view_cfg.is_empty():
		return
	if street_on:
		_set_street(false)
	cine = false
	mode_2d = false
	if sat_view_on:
		sat_view_on = false
		_reset_view()
		return
	sat_view_on = true
	t_target = _vec(sat_view_cfg["target"])
	t_range = float(sat_view_cfg["range"])
	t_heading = float(sat_view_cfg.get("heading_deg", 0.0))
	t_pitch = float(sat_view_cfg.get("pitch_deg", 20.0))


func _cycle_fresnel() -> void:
	if fresnel_group != null:
		_set_fresnel_exaggeration({1.0: 4.0, 4.0: 25.0}.get(fresnel_exag, 1.0))


func _cycle_basemap() -> void:
	var keys: Array = BASEMAPS.keys()
	_set_basemap(str(keys[(keys.find(basemap) + 1) % keys.size()]), photo_asset_id)


func _save_screenshot() -> void:
	var dir := ProjectSettings.globalize_path("user://screenshots")
	DirAccess.make_dir_recursive_absolute(dir)
	var path := "%s/sharc_%d.png" % [dir, Time.get_unix_time_from_system()]
	get_viewport().get_texture().get_image().save_png(path)
	print("SHARC screenshot saved: ", path)


func _tidy_credits() -> void:
	if credit == null:
		var found := find_children("*", "CesiumGDCreditSystem", true, false)
		if found.is_empty():
			return
		credit = found[0] as Control
	var vp := get_viewport().get_visible_rect().size
	var s := 0.46
	var cur := credit.scale.x
	var r := Rect2(Vector2.ZERO, credit.size)
	for c in credit.find_children("*", "Control", true, false):
		var cc := c as Control
		r = r.merge(Rect2((cc.global_position - credit.global_position) / maxf(cur, 0.01), cc.size))
	# Known plugin issue: its DocumentContainer decodes the UTF-8 credits as Latin-1 ("Â©"). It only exposes
	# set_html and rewrites the HTML itself, so the text cannot be fixed from here.
	credit.scale = Vector2(s, s)
	credit.pivot_offset = Vector2.ZERO
	credit.modulate = Color(1, 1, 1, 0.7)
	credit.position = Vector2(vp.x - 6.0, vp.y - 4.0) - r.end * s


# ---------------------------------------------------------------------------------------------- Ground Elevation Lift
func _collect_meshes(node: Node, out: Array) -> void:
	for c in node.get_children():
		if c is MeshInstance3D and (c as MeshInstance3D).is_visible_in_tree() and (c as MeshInstance3D).mesh != null:
			out.append(c)
		_collect_meshes(c, out)


func _add_ground_collider(m: MeshInstance3D) -> void:
	var body := StaticBody3D.new()
	body.name = "SharcGround"
	# With terrain + OSM the buildings tileset is an obstacle, not ground: own layer, so the ground lift ignores it.
	var ground_ts := basemap == "photo" or _tileset_index(m) == 0
	body.collision_layer = GROUND_LAYER if ground_ts else OBSTACLE_LAYER
	body.collision_mask = 0
	var shape := CollisionShape3D.new()
	var tri := m.mesh.create_trimesh_shape()
	if tri is ConcavePolygonShape3D:
		# Tile winding is mirrored by the ECEF->Godot axis swap: without this the downward rays hit back faces
		# and are ignored, so the ground lift never locked on terrain tiles.
		(tri as ConcavePolygonShape3D).backface_collision = true
	shape.shape = tri
	body.add_child(shape)
	m.add_child(body)
	ground_bodies.append(body)


func _prune_ground_bodies() -> void:
	## A hidden StaticBody3D still collides. When Cesium refines a tile it hides the coarse parent, so its collider
	## must go, or the rays keep hitting the first coarse LOD (tens of metres off) and the lift never refines.
	## remove_child takes the body out of the physics space at once (queue_free alone waits for the frame end).
	var alive: Array = []
	for body in ground_bodies:
		if not is_instance_valid(body):
			continue
		var owner_mesh := (body as Node).get_parent() as MeshInstance3D
		if owner_mesh == null or not owner_mesh.is_visible_in_tree():
			if owner_mesh != null:
				owner_mesh.remove_child(body)
			(body as Node).queue_free()
			continue
		alive.append(body)
	ground_bodies = alive


func _measure_ground() -> void:
	var meshes: Array = []
	# Photogrammetry is one surface; with terrain + OSM buildings only the terrain (first tileset) is ground.
	for ts in (tilesets if basemap == "photo" else tilesets.slice(0, 1)):
		_collect_meshes(ts, meshes)
	if meshes.is_empty():
		return
	var base := Transform3D(A * enu_to_ecef, A * Vector3(float(ref_ecef[0]) - float(origin_ecef[0]),
			float(ref_ecef[1]) - float(origin_ecef[1]), float(ref_ecef[2]) - float(origin_ecef[2])))
	var inv_base := base.affine_inverse()
	var d_w: Vector3 = (base.basis * Vector3(0, 0, -1)).normalized()
	_prune_ground_bodies()
	var built := 0
	for mi in meshes:
		var m := mi as MeshInstance3D
		if m.has_node("SharcGround") or built >= 24:
			continue
		var inv := m.global_transform.affine_inverse()
		var o_l: Vector3 = inv * (base * Vector3(0, 0, GROUND_PROBE_TOP_M))
		var d_l: Vector3 = (inv.basis * d_w).normalized()
		if not m.get_aabb().grow(180.0).intersects_segment(o_l, o_l + d_l * 2.0 * GROUND_PROBE_TOP_M):
			continue
		_add_ground_collider(m)
		built += 1
	var space := get_world_3d().direct_space_state
	var heights: Array = []
	for gx in range(-2, 3):
		for gy in range(-2, 3):
			var o_w: Vector3 = base * Vector3(gx * 60.0, gy * 60.0, GROUND_PROBE_TOP_M)
			var q := PhysicsRayQueryParameters3D.create(o_w, o_w + d_w * 2.0 * GROUND_PROBE_TOP_M, GROUND_LAYER)
			var hit := space.intersect_ray(q)
			if not hit.is_empty():
				heights.append((inv_base * (hit["position"] as Vector3)).z)
	ground_tries += 1
	if heights.size() < (12 if ground_tries < 20 else 5):
		return
	heights.sort()
	var h: float = float(heights[int(floor(0.2 * float(heights.size() - 1)))])
	# Keep refining while Cesium streams finer tiles: the first hits come from coarse parents (tens of metres off;
	# photogrammetry settles after ~20 s). Lock once the height and the tile count stop changing for 6 probes.
	if ground_ok:
		# Refinement after the lock: photogrammetry often looks stable on a coarse wave for several seconds. Accept a
		# change only with at least as many tiles as at the lock, then move the overlay and re-drape everything.
		if heights.size() >= 15 and meshes.size() >= ground_lock_meshes and absf(h - ground_h) > 0.5:
			ground_h = h
			ground_lock_meshes = meshes.size()
			dz_cache.clear()   # terrain heights are stored relative to the lifted overlay
			_place_overlay()
			if orbit and not street_on:
				_apply_orbit()
			print("SHARC ground lift refined: %.1f m above the reference altitude (%d tile meshes)" % [h, meshes.size()])
			_drape_overlay()
			if fresnel_on:
				_check_fresnel_obstruction()
		return
	if absf(h - ground_h) <= 0.5 and meshes.size() == ground_last_meshes and heights.size() >= 15:
		ground_stable += 1
	else:
		ground_stable = 0
	ground_last_meshes = meshes.size()
	ground_ok = ground_stable >= 6 or ground_tries >= 90
	if ground_ok:
		ground_refine_until = Time.get_ticks_msec() + 60000
		ground_lock_meshes = meshes.size()
	if absf(h - ground_h) > 0.25:
		ground_h = h
		_place_overlay()
		if orbit and not street_on:
			_apply_orbit()   # the orbit pivot sits on the measured ground, not on the ellipsoid
		print("SHARC ground lift: %.1f m above the reference altitude (%d of 25 rays hit, %d tile meshes)" % [h, heights.size(), meshes.size()])
	if ground_ok:
		_drape_overlay()
		if fresnel_on:
			_check_fresnel_obstruction()


func _tileset_index(n: Node) -> int:
	while n != null:
		var i := tilesets.find(n)
		if i >= 0:
			return i
		n = n.get_parent()
	return -1


static func knife_edge_loss_db(nu: float) -> float:
	## Single knife-edge diffraction loss J(nu), ITU-R P.526-15 eq. (31); 0 dB for nu <= -0.78.
	if nu <= -0.78:
		return 0.0
	return 6.9 + 20.0 * log(sqrt(pow(nu - 0.1, 2.0) + 1.0) + nu - 0.1) / log(10.0)


func _check_fresnel_obstruction() -> void:
	## Path-profile check of every first-Fresnel link against the loaded 3D tiles (terrain, OSM buildings or
	## photogrammetry). The engine scene is flat, the real ground is not, so each terminal is placed at its engine
	## height above the ground under it (the usual path-profile convention). Per sample: clearance c = height of the
	## terminal-to-terminal line above the first surface hit straight below it, perpendicular to the line,
	## r1 = sqrt(lambda d1 d2 / d). The worst sample gives nu = -sqrt(2) c / r1 and the knife-edge loss J(nu),
	## ITU-R P.526. Clear when c >= 0.6 r1 everywhere, partial when 0 <= c < 0.6 r1, blocked when c < 0.
	## Cesium streams tiles for the view only: samples keep the last surface seen, and the check re-runs when the
	## camera stops, until every profile is complete.
	if fresnel_group == null or tilesets.is_empty():
		return
	var old := fresnel_group.get_node_or_null("Obstruction")
	if old != null:
		fresnel_group.remove_child(old)
		old.queue_free()
	var marks := Node3D.new()
	marks.name = "Obstruction"
	fresnel_group.add_child(marks)
	var meshes: Array = []
	for ts in tilesets:   # obstacles: every visible surface, buildings included
		_collect_meshes(ts, meshes)
	var t0 := Time.get_ticks_usec()
	var probe := _make_probe(meshes, 40 if basemap == "photo" else 160)
	obst_incomplete = false
	for holder in fresnel_group.get_children():
		if holder == marks or not (holder as Node).has_node("Zone"):
			continue
		var zi := (holder as Node).get_node("Zone") as MeshInstance3D
		var lam: float = float(zi.get_meta("lambda"))
		var foci: Array = zi.get_meta("foci0")   # flat engine geometry; "foci" holds the draped one
		var a: Vector3 = foci[0]
		var b: Vector3 = foci[1]
		var flat := Vector2(b.x - a.x, b.y - a.y).length()
		if lam <= 0.0 or flat < 1.0:
			continue
		var n_s := clampi(int(flat / 4.0), 24, 96)
		# prof[0] / prof[n_s]: ground under each terminal; prof[1..n_s-1]: first surface (roofs, trees) on the path.
		var prof: Array = zi.get_meta("prof") if zi.has_meta("prof") else []
		var prof_key := "%s@%.1f" % [basemap, ground_h]   # heights are stored relative to the lifted overlay
		if prof.size() != n_s + 1 or str(zi.get_meta("prof_map", "")) != prof_key:
			prof = []
			prof.resize(n_s + 1)
			prof.fill(NAN)
		for i in range(0, n_s + 1):
			var t := float(i) / float(n_s)
			var p := a.lerp(b, t)
			var z: float
			if i == 0 or i == n_s:
				z = _surface_z(probe, p.x, p.y, GROUND_LAYER, 6.0)
			else:
				z = _surface_z(probe, p.x, p.y, GROUND_LAYER | OBSTACLE_LAYER, 0.0)
			if not is_nan(z):
				prof[i] = z
		zi.set_meta("prof", prof)
		zi.set_meta("prof_map", prof_key)
		var mat := (zi.mesh as PrimitiveMesh).material as StandardMaterial3D
		if mat != null:   # a re-run starts from the link colour again
			var c0: Color = zi.get_meta("rgba")
			mat.albedo_color = Color(c0.r, c0.g, c0.b, 0.04)
		var known := 0
		for i in range(1, n_s):
			if not is_nan(float(prof[i])):
				known += 1
		var complete := known == n_s - 1 and not is_nan(float(prof[0])) and not is_nan(float(prof[n_s]))
		if not complete:
			obst_incomplete = true
		# terminal = local ground + engine antenna height; the drape cache gives the same ground the models stand on
		var ga: float = float(dz_cache[_dz_key(a)]) if dz_cache.has(_dz_key(a)) else float(prof[0])
		var gb: float = float(dz_cache[_dz_key(b)]) if dz_cache.has(_dz_key(b)) else float(prof[n_s])
		if is_nan(ga) or is_nan(gb) or known == 0:
			zi.set_meta("obstruction", {"state": "no tile data", "known": known, "samples": n_s - 1})
			continue
		var ta := Vector3(a.x, a.y, ga + a.z)
		var tb := Vector3(b.x, b.y, gb + b.z)
		var dist := ta.distance_to(tb)
		var cos_el := Vector2(tb.x - ta.x, tb.y - ta.y).length() / dist
		var worst_ratio := INF
		var worst_pt := Vector3.ZERO
		for i in range(1, n_s):
			if is_nan(float(prof[i])):
				continue
			var t := float(i) / float(n_s)
			var d1 := t * dist
			var r1 := sqrt(lam * d1 * (dist - d1) / dist)
			var ratio := (lerpf(ta.z, tb.z, t) - float(prof[i])) * cos_el / r1
			if ratio < worst_ratio:
				worst_ratio = ratio
				worst_pt = Vector3(lerpf(a.x, b.x, t), lerpf(a.y, b.y, t), float(prof[i]))
		var nu := -sqrt(2.0) * worst_ratio
		var loss := knife_edge_loss_db(nu)
		var state := "clear" if worst_ratio >= 0.6 else ("partially obstructed" if worst_ratio >= 0.0 else "line of sight blocked")
		if worst_ratio >= 0.6 and not complete:
			state = "no tile data"   # nothing blocks the part seen so far, but the profile is not complete
		zi.set_meta("obstruction", {"state": state, "ratio": worst_ratio, "nu": nu, "loss_db": loss,
				"known": known, "samples": n_s - 1})
		print("SHARC fresnel obstruction %s: %s, worst clearance %.2f r1, nu %.2f, knife-edge loss %.1f dB, terminals %.1f / %.1f m, %d of %d samples"
				% [holder.name, state, worst_ratio, nu, loss, ta.z, tb.z, known, n_s - 1])
		if worst_ratio >= 0.6:
			continue
		if mat != null:
			var tint := Color(1.0, 0.72, 0.18) if worst_ratio >= 0.0 else Color(1.0, 0.25, 0.22)
			mat.albedo_color = Color(tint.r, tint.g, tint.b, 0.07)
		var dot := MeshInstance3D.new()
		var sm := SphereMesh.new()
		sm.radius = 1.2
		sm.height = 2.4
		sm.material = _glow_material(Color(1.0, 0.3, 0.25), 0.95)
		dot.mesh = sm
		dot.position = worst_pt
		marks.add_child(dot)
		marks.add_child(_label3d("Fresnel %s\nclearance %.0f %% of r1, J(nu) %.1f dB" % [state, 100.0 * worst_ratio, loss],
				worst_pt, Color(1.0, 0.78, 0.6), 13, 18.0))
	print("SHARC fresnel obstruction check: %.0f ms, %d colliders built, profiles %s" % [
			(Time.get_ticks_usec() - t0) / 1000.0, int(probe["built"]), "incomplete" if obst_incomplete else "complete"])


func _make_probe(meshes: Array, cap: int) -> Dictionary:
	## Ray-probe context in the reference ENU frame. Meshes still without a collider are kept with their footprint
	## (xy rectangle in that frame), so a probe only builds colliders for the tiles right under it.
	_prune_ground_bodies()
	var base := Transform3D(A * enu_to_ecef, A * Vector3(float(ref_ecef[0]) - float(origin_ecef[0]),
			float(ref_ecef[1]) - float(origin_ecef[1]), float(ref_ecef[2]) - float(origin_ecef[2])))
	var inv_base := base.affine_inverse()
	var rects: Array = []
	for mi in meshes:
		var m := mi as MeshInstance3D
		if m.has_node("SharcGround"):
			continue
		var ab := m.get_aabb()
		var xf := inv_base * m.global_transform
		var c0: Vector3 = xf * ab.get_endpoint(0)
		var r := Rect2(Vector2(c0.x, c0.y), Vector2.ZERO)
		for k in range(1, 8):
			var c: Vector3 = xf * ab.get_endpoint(k)
			r = r.expand(Vector2(c.x, c.y))
		rects.append([m, r.grow(1.0), false])   # [mesh, footprint, collider built]
	# Bucket the footprints on a 250 m grid so a ray only looks at the tiles of its own cell.
	var grid := {}
	var big: Array = []
	for e in rects:
		var fr: Rect2 = e[1]
		var c0i := Vector2i(floori(fr.position.x / 250.0), floori(fr.position.y / 250.0))
		var c1i := Vector2i(floori(fr.end.x / 250.0), floori(fr.end.y / 250.0))
		if (c1i.x - c0i.x + 1) * (c1i.y - c0i.y + 1) > 64:
			big.append(e)   # coarse tiles kilometres wide: checked by every ray
			continue
		for cx in range(c0i.x, c1i.x + 1):
			for cy in range(c0i.y, c1i.y + 1):
				var key := Vector2i(cx, cy)
				if not grid.has(key):
					grid[key] = []
				(grid[key] as Array).append(e)
	return {"base": base, "inv_base": inv_base, "grid": grid, "big": big, "built": 0, "cap": cap,
			"space": get_world_3d().direct_space_state, "down": (base.basis * Vector3(0, 0, -1)).normalized()}


func _dz_key(v: Vector3) -> Vector2i:
	return Vector2i(roundi(v.x * 4.0), roundi(v.y * 4.0))   # 0.25 m: photogrammetry is sharp at roof edges


func _gz(v: Vector3) -> Vector3:
	## Flat engine position -> on the real terrain (engine height kept above the local ground), once it is known.
	if v.z > DRAPE_MAX_Z:
		return v
	var key := _dz_key(v)
	return v + Vector3(0, 0, float(dz_cache[key])) if dz_cache.has(key) else v


func _reg_drape(n: Node, kind: String, a: Vector3, b: Vector3 = Vector3.ZERO) -> void:
	drape_items.append({"n": n, "k": kind, "a": a, "b": b})


func _place_ues() -> void:
	for i in range(mini(ue_nodes.size(), ue_pos0.size())):
		(ue_nodes[i] as Node3D).position = _gz(ue_pos0[i])
	for i in range(mini(link_meshes.size(), link_card_data.size())):
		var lk: Dictionary = link_card_data[i]
		_reposition_tube(link_meshes[i] as MeshInstance3D, _gz(_vec(lk["a"])), _gz(_vec(lk["b"])),
				_color(lk.get("rgba", [0.3, 0.85, 1.0, 0.9])))


func _drape_overlay() -> void:
	## Moves the flat engine scene onto the terrain: each station, UE, beam, cone, link, interference path and
	## Fresnel zone keeps its engine height above the ground under it. Heat maps and ground fills are drawn without
	## depth test, so they already cover the relief. Points with no tile loaded yet stay flat and are retried
	## when the camera stops (Cesium streams the tiles in view only).
	if overlay == null or tilesets.is_empty():
		return
	var t0 := Time.get_ticks_usec()
	var pts: Array = []
	for it in drape_items:
		pts.append(it["a"])
		if str(it["k"]) in ["axis", "line", "fresnel"]:
			pts.append(it["b"])
	pts.append_array(ue_pos0)
	for lk in link_card_data:
		pts.append(_vec((lk as Dictionary)["a"]))
		pts.append(_vec((lk as Dictionary)["b"]))
	if typeof(snap_data) == TYPE_DICTIONARY and not snap_data.is_empty():
		var ue_h := float(snap_data.get("ue_h", 1.5))
		for bxyz in snap_data.get("bs_xyz", []):
			pts.append(_vec(bxyz))
		for f in snap_data.get("frames", []):
			var fx: Array = (f as Dictionary).get("x", [])
			var fy: Array = (f as Dictionary).get("y", [])
			for i in range(mini(fx.size(), fy.size())):
				pts.append(Vector3(float(fx[i]), float(fy[i]), ue_h))
	var meshes: Array = []
	for ts in (tilesets if basemap == "photo" else tilesets.slice(0, 1)):   # ground only, not OSM roofs
		_collect_meshes(ts, meshes)
	var probe := _make_probe(meshes, 40 if basemap == "photo" else 160)   # photogrammetry trimesh ~17 ms each
	var spread := 6.0 if basemap == "photo" else 0.0   # photogrammetry: lowest of a 3 x 3 grid, not a roof or a tree
	drape_incomplete = false
	var placed := 0
	var missing := 0
	for v in pts:
		var p: Vector3 = v
		if p.z > DRAPE_MAX_Z or dz_cache.has(_dz_key(p)):
			continue
		var z := _surface_z(probe, p.x, p.y, GROUND_LAYER, spread)
		if is_nan(z):
			drape_incomplete = true
			missing += 1
			continue
		dz_cache[_dz_key(p)] = z
		placed += 1
	if placed == 0:
		return
	for it in drape_items:
		var n: Node = it["n"]
		if not is_instance_valid(n):
			continue
		var a: Vector3 = it["a"]
		var b: Vector3 = it["b"]
		var a2 := _gz(a)
		var b2 := _gz(b)
		match str(it["k"]):
			"pos":
				(n as Node3D).position = a2
			"shift":
				(n as Node3D).position = Vector3(0, 0, a2.z - a.z)
			"axis":   # holder at a, geometry along local +y over |b - a|
				var l0 := maxf(a.distance_to(b), 0.1)
				var l1 := maxf(a2.distance_to(b2), 0.1)
				var bb := _basis_y_to((b2 - a2) / l1)
				(n as Node3D).transform = Transform3D(Basis(bb.x, bb.y * (l1 / l0), bb.z), a2)
			"line":
				var tmp := _line3d([[a2.x, a2.y, a2.z], [b2.x, b2.y, b2.z]], Color.WHITE)
				(n as MeshInstance3D).mesh = tmp.mesh
				tmp.free()
			"fresnel":
				_redraw_fresnel(n as Node3D, a2, b2)
	_set_fresnel_exaggeration(fresnel_exag)
	if play_on:
		_apply_snapshot_frame(play_idx)
	else:
		_place_ues()
	var lo := INF
	var hi := -INF
	for k in dz_cache:
		lo = minf(lo, float(dz_cache[k]))
		hi = maxf(hi, float(dz_cache[k]))
	print("SHARC drape: %d points placed on the terrain (ground %.1f to %.1f m around the centre), %d without tile data yet, %.0f ms, %d colliders built"
			% [placed, lo, hi, missing, (Time.get_ticks_usec() - t0) / 1000.0, int(probe["built"])])
	if args.has("selftest"):
		_drape_selftest()


func _drape_selftest() -> void:
	## Independent check: a fresh vertical ray under each draped station model must hit the ground at the model's
	## foot (model z minus its engine height).
	var space := get_world_3d().direct_space_state
	var worst := 0.0
	var n := 0
	for it in drape_items:
		if str(it["k"]) != "pos" or not is_instance_valid(it["n"]):
			continue
		var a: Vector3 = it["a"]
		if not dz_cache.has(_dz_key(a)):
			continue
		var node := it["n"] as Node3D
		var foot := node.position - Vector3(0, 0, a.z)
		var offs := [-6.0, 0.0, 6.0] if basemap == "photo" else [0.0]
		var z := NAN
		for ox in offs:
			for oy in offs:
				var top := overlay.to_global(Vector3(foot.x + ox, foot.y + oy, GROUND_PROBE_TOP_M))
				var bot := overlay.to_global(Vector3(foot.x + ox, foot.y + oy, -GROUND_PROBE_TOP_M))
				var hit := space.intersect_ray(PhysicsRayQueryParameters3D.create(top, bot, GROUND_LAYER))
				if not hit.is_empty():
					var hz := overlay.to_local(hit["position"] as Vector3).z
					z = hz if is_nan(z) else minf(z, hz)
		if is_nan(z):
			continue
		worst = maxf(worst, absf(z - foot.z))
		n += 1
	print("SHARC drape selftest: %d stations, worst |model foot - ground| %.2f m" % [n, worst])


func _redraw_fresnel(holder: Node3D, a: Vector3, b: Vector3) -> void:
	## Same exact prolate spheroid as _fresnel, for moved endpoints: foci at the terminals, semi-major axis
	## (d + lambda/2) / 2, semi-minor sqrt(semi-major^2 - (d/2)^2).
	var zi := holder.get_node("Zone") as MeshInstance3D
	var d := maxf(a.distance_to(b), 0.01)
	var lam := float(zi.get_meta("lambda"))
	holder.transform = Transform3D(_basis_y_to((b - a) / d), (a + b) * 0.5)
	for c in holder.get_children():
		if c != zi and c is MeshInstance3D and (c as MeshInstance3D).mesh is CylinderMesh:
			((c as MeshInstance3D).mesh as CylinderMesh).height = d
	zi.set_meta("foci", [a, b])
	zi.set_meta("dist", d)
	if lam > 0.0:
		var half := 0.5 * (d + 0.5 * lam)
		zi.set_meta("half", half)
		zi.set_meta("r", sqrt(maxf(half * half - 0.25 * d * d, 0.0)))
	else:
		zi.set_meta("half", 0.5 * d)


func _surface_z(probe: Dictionary, x: float, y: float, mask: int, spread: float) -> float:
	## Height (overlay frame) of the first tile surface straight below (x, y), or NAN where no tile is loaded.
	## spread > 0 takes the lowest of a 3 x 3 grid, so a terminal next to a wall or under a tree finds the ground.
	var base: Transform3D = probe["base"]
	var best := NAN
	var offs := [0.0] if spread <= 0.0 else [-spread, 0.0, spread]
	for ox in offs:
		for oy in offs:
			var top := Vector3(x + ox, y + oy, GROUND_PROBE_TOP_M)
			var xy := Vector2(x + ox, y + oy)
			var cell := Vector2i(floori(xy.x / 250.0), floori(xy.y / 250.0))
			for e in ((probe["grid"] as Dictionary).get(cell, []) as Array) + (probe["big"] as Array):
				if bool(e[2]) or not (e[1] as Rect2).has_point(xy):
					continue
				if int(probe["built"]) >= int(probe["cap"]):
					return NAN   # a tile here has no collider yet (budget spent): retry later, not a partial answer
				_add_ground_collider(e[0] as MeshInstance3D)
				e[2] = true
				probe["built"] = int(probe["built"]) + 1
			var o_w: Vector3 = base * top
			var q := PhysicsRayQueryParameters3D.create(o_w, o_w + (probe["down"] as Vector3) * 2.0 * GROUND_PROBE_TOP_M, mask)
			var hit: Dictionary = (probe["space"] as PhysicsDirectSpaceState3D).intersect_ray(q)
			if hit.is_empty():
				continue
			var z: float = ((probe["inv_base"] as Transform3D) * (hit["position"] as Vector3)).z - ground_h
			best = z if is_nan(best) else minf(best, z)
	return best


# ---------------------------------------------------------------------------------------------- HUD & Environment
func _build_hud() -> void:
	var layer := CanvasLayer.new()
	add_child(layer)
	var box := VBoxContainer.new()
	box.position = Vector2(14, 12)
	box.add_theme_constant_override("separation", 6)
	layer.add_child(box)
	hud = _hud_label(box, 13)
	hud_help = _hud_label(box, 12)
	hud_help_until_ms = 0
	_update_hud()


func _card_style() -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.05, 0.07, 0.10, 0.55)
	style.set_corner_radius_all(8)
	style.content_margin_left = 12
	style.content_margin_right = 12
	style.content_margin_top = 7
	style.content_margin_bottom = 7
	style.border_width_left = 3
	style.border_color = Color(0.30, 0.78, 1.0, 0.9)
	return style


func _hud_label(parent: Control, size: int) -> Label:
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _card_style())
	var label := Label.new()
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", Color(0.93, 0.96, 1.0, 0.95))
	panel.add_child(label)
	parent.add_child(panel)
	label.set_meta("panel", panel)
	return label


func _update_hud() -> void:
	var tiles := tiles_loaded()
	var line := "SHARC  ·  Godot 4"
	line += "  ·  %s  ·  %d tiles" % [str(BASEMAPS[basemap]["title"]), tiles] if tileset != null else "  ·  engine scene only (no ion token)"
	if street_on:
		line += "\nStreet view (eye %.1f m)  ·  WASD move, drag look, Shift run, Esc leave" % street_eye
	elif orbit:
		line += "\n%.0f m  ·  heading %.0f°  ·  pitch %.0f°" % [orbit_range, orbit_heading, orbit_pitch]
	hud.text = line
	var vp := get_viewport().get_visible_rect().size
	if specs_panel != null:
		var k := clampf((vp.y - 70.0) / maxf(specs_panel.size.y + 12.0, 1.0), 0.55, 1.0)
		specs_panel.pivot_offset = Vector2(specs_panel.size.x, 0.0)
		specs_panel.scale = Vector2(k, k)
		specs_panel.position = Vector2(vp.x - specs_panel.size.x - 14.0, 12.0)
	var lift := 14.0
	if plots_panel != null and plots_panel.has_meta("tex"):
		var ptex := plots_panel.get_meta("tex") as TextureRect
		var w := minf(vp.x * 0.74, 1100.0)
		ptex.custom_minimum_size = Vector2(w, w / maxf(float(ptex.get_meta("aspect")), 0.5))
		plots_panel.size = Vector2.ZERO
		plots_panel.position = Vector2(14.0, vp.y - plots_panel.size.y - 14.0)
		if plots_panel.visible:
			lift += plots_panel.size.y + 10.0
	if legend_panel != null and legend_panel.visible:
		legend_panel.position = Vector2(14.0, vp.y - legend_panel.size.y - lift)
	if readout_panel != null and readout_panel.visible:
		readout_panel.position = Vector2(vp.x - readout_panel.size.x - 14.0, vp.y - readout_panel.size.y - 34.0)
	_tidy_credits()
	var show_help := orbit and (help_open or Time.get_ticks_msec() < hud_help_until_ms)
	(hud_help.get_meta("panel") as Control).visible = show_help
	hud_help.text = "Left drag  orbit   Shift+drag  tilt\nRight / middle drag  pan   Wheel  zoom\nDouble-click  fly closer   Right-click  place / coords\nR  reset   N  north-up   T  2D / 3D   C  cinematic\nClick a link  link budget   Click a satellite  its beams\nH  hide this help"


func _build_world(sun_cfg: Dictionary) -> void:
	sun_cfg_cur = sun_cfg
	env = Environment.new()
	env.background_mode = Environment.BG_SKY
	var sky := Sky.new()
	var sky_mat := PhysicalSkyMaterial.new()
	sky_mat.rayleigh_coefficient = 2.2
	sky_mat.rayleigh_color = Color(0.30, 0.45, 0.78)
	sky_mat.mie_coefficient = 0.006
	sky_mat.mie_eccentricity = 0.8
	sky_mat.mie_color = Color(0.85, 0.80, 0.72)
	sky_mat.turbidity = 9.0
	sky_mat.sun_disk_scale = 1.0
	sky_mat.ground_color = Color(0.45, 0.50, 0.55)
	sky_mat.energy_multiplier = 1.4
	sky.sky_material = sky_mat
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.75
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.tonemap_white = 6.0
	env.ssao_enabled = true
	env.ssao_radius = 6.0
	env.ssao_intensity = 1.6
	env.fog_enabled = true
	env.fog_light_color = Color(0.70, 0.78, 0.90)
	env.fog_density = 0.00002
	env.fog_sky_affect = 0.0
	env.fog_aerial_perspective = 0.35
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.12
	env.adjustment_contrast = 1.06
	env.glow_enabled = true
	env.glow_intensity = 0.9
	env.glow_bloom = 0.08
	env.glow_hdr_threshold = 1.1
	get_viewport().msaa_3d = Viewport.MSAA_4X
	get_viewport().screen_space_aa = Viewport.SCREEN_SPACE_AA_FXAA
	var we := WorldEnvironment.new()
	we.environment = env
	add_child(we)
	sun = DirectionalLight3D.new()
	sun.name = "Sun"
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 6000.0
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS
	sun.light_energy = 2.3
	sun.light_color = Color(1.0, 0.93, 0.83)
	sun.light_angular_distance = 0.6
	sun.light_volumetric_fog_energy = 1.5
	add_child(sun)
	var attrs := CameraAttributesPractical.new()
	attrs.dof_blur_far_enabled = true
	attrs.dof_blur_far_distance = 7000.0
	attrs.dof_blur_far_transition = 6000.0
	attrs.dof_blur_amount = 0.04
	attrs.auto_exposure_enabled = false
	cam.attributes = attrs
	dof_attrs = attrs
	_aim_sun()


# ---------------------------------------------------------------------------------------------- Fresnel, GLB, Beams
func _fresnel(f: Dictionary) -> Node3D:
	var a := _vec(f["a"])
	var b := _vec(f["b"])
	var color := _color(f["rgba"])
	var d := a.distance_to(b)
	var holder := Node3D.new()
	holder.name = str(f.get("name", "link"))
	holder.transform = Transform3D(_basis_y_to((b - a).normalized()), (a + b) * 0.5)
	var line := CylinderMesh.new()
	line.top_radius = 0.25
	line.bottom_radius = 0.25
	line.height = d
	line.radial_segments = 6
	line.rings = 1
	line.material = _glow_material(color, 0.95)
	var li := MeshInstance3D.new()
	li.mesh = line
	holder.add_child(li)
	var zone := SphereMesh.new()
	zone.radius = 1.0
	zone.height = 2.0
	zone.radial_segments = 48
	zone.rings = 24
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.albedo_color = Color(color.r, color.g, color.b, 0.04)
	mat.rim_enabled = true
	mat.rim = 1.0
	mat.rim_tint = 0.0
	zone.material = mat
	var zi := MeshInstance3D.new()
	zi.name = "Zone"
	zi.mesh = zone
	zi.set_meta("r", float(f["radius_m"]))
	var half := float(f.get("half_m", d * 0.5))
	zi.set_meta("half", half)
	zi.set_meta("lambda", float(f.get("lambda_m", 0.0)))
	zi.set_meta("dist", float(f.get("dist_m", d)))
	zi.set_meta("foci", [a, b])
	zi.set_meta("foci0", [a, b])
	zi.set_meta("rgba", color)
	zi.scale = Vector3(float(f["radius_m"]), half, float(f["radius_m"]))
	holder.add_child(zi)
	return holder


func _fresnel_selftest() -> void:
	_set_fresnel_exaggeration(1.0)
	var worst_path := 0.0
	var worst_tip := 0.0
	var worst_centre := 0.0
	var worst_axis := 0.0
	var checked := 0
	for holder in fresnel_group.get_children():
		var zi := holder.get_node_or_null("Zone") as MeshInstance3D
		if zi == null:
			continue
		var foci: Array = zi.get_meta("foci")
		var lam: float = float(zi.get_meta("lambda"))
		if lam <= 0.0:
			continue
		var node := holder as Node3D
		var link: Vector3 = (foci[1] as Vector3) - (foci[0] as Vector3)
		worst_centre = maxf(worst_centre, node.transform.origin.distance_to(((foci[0] as Vector3) + (foci[1] as Vector3)) * 0.5))
		worst_axis = maxf(worst_axis, node.transform.basis.y.angle_to(link))
		var dd: float = float(zi.get_meta("dist"))
		var sx := zi.scale.x
		var sy := zi.scale.y
		worst_tip = maxf(worst_tip, absf(sy - 0.5 * (dd + lam * 0.5)))
		for ti in range(0, 9):
			for pi in range(0, 8):
				var th := PI * ti / 8.0
				var ph := TAU * pi / 8.0
				var px := sx * sin(th) * cos(ph)
				var py := sy * cos(th)
				var pz := sx * sin(th) * sin(ph)
				var diff := sqrt(px * px + pow(py + dd * 0.5, 2) + pz * pz) + sqrt(px * px + pow(py - dd * 0.5, 2) + pz * pz) - dd
				worst_path = maxf(worst_path, absf(diff - lam * 0.5) / (lam * 0.5))
		checked += 1
	print("SHARC fresnel selftest: %d zones; centre error %.6f m, axis error %.6f rad, tip error %.6f m (tips lambda/4 beyond the ends), worst path-difference error %.6f of lambda/2" % [checked, worst_centre, worst_axis, worst_tip, worst_path])
	_set_fresnel_exaggeration(1.0)
	print("SHARC knife-edge selftest: J(-0.78) %.3f dB, J(0) %.3f dB, J(1) %.3f dB, J(2.4) %.3f dB" % [
			knife_edge_loss_db(-0.78), knife_edge_loss_db(0.0), knife_edge_loss_db(1.0), knife_edge_loss_db(2.4)])


func _set_fresnel_exaggeration(k: float) -> void:
	fresnel_exag = k
	if fresnel_group == null:
		return
	for holder in fresnel_group.get_children():
		var zi := holder.get_node_or_null("Zone") as MeshInstance3D
		if zi == null:
			continue   # the "Obstruction" markers node
		var r: float = float(zi.get_meta("r")) * k
		zi.scale = Vector3(r, float(zi.get_meta("half")), r)


func _load_glb(path: String) -> Node3D:
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	var err := doc.append_from_file(path, state)
	if err != OK:
		push_warning("SHARC: cannot read %s (error %d)" % [path, err])
		return null
	return doc.generate_scene(state) as Node3D


func _segment(seg: Dictionary) -> Node3D:
	var a := _vec(seg["a"])
	var b := _vec(seg["b"])
	var color := _color(seg["rgba"])
	var length := maxf(a.distance_to(b), 0.1)
	var holder := Node3D.new()
	holder.name = str(seg.get("name", "beam"))
	holder.transform = Transform3D(_basis_y_to((b - a).normalized()), a)
	var rad := float(seg.get("radius_m", 0.8))
	if bool(seg.get("dashed", false)):
		var n_dashes := 14
		var dash_mat := _glow_material(color, 0.78)
		for k in range(n_dashes):
			var y0 := length * float(k) / float(n_dashes)
			var dh := length * 0.52 / float(n_dashes)
			var dtube := CylinderMesh.new()
			dtube.top_radius = rad
			dtube.bottom_radius = rad
			dtube.height = dh
			dtube.radial_segments = 6
			dtube.material = dash_mat
			var dmi := MeshInstance3D.new()
			dmi.mesh = dtube
			dmi.position = Vector3(0, y0 + dh * 0.5, 0)
			dmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			holder.add_child(dmi)
	else:
		var tube := CylinderMesh.new()
		tube.top_radius = rad
		tube.bottom_radius = rad
		tube.height = length
		tube.radial_segments = 8
		tube.rings = 1
		tube.material = _glow_material(color, 0.9)
		var mi := MeshInstance3D.new()
		mi.mesh = tube
		mi.position = Vector3(0, length * 0.5, 0)
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		holder.add_child(mi)
	var particles := GPUParticles3D.new()
	var pm := ParticleProcessMaterial.new()
	pm.direction = Vector3(0, 1, 0)
	pm.spread = 0.0
	pm.gravity = Vector3.ZERO
	pm.initial_velocity_min = length / 1.6
	pm.initial_velocity_max = length / 1.6
	particles.process_material = pm
	particles.lifetime = 1.6
	particles.amount = 10
	particles.local_coords = true
	var dot := SphereMesh.new()
	dot.radius = rad * 2.1
	dot.height = dot.radius * 2.0
	dot.material = _glow_material(color.lightened(0.3), 1.0)
	particles.draw_pass_1 = dot
	particles.visibility_aabb = AABB(Vector3(-5, -1, -5), Vector3(10, length + 2, 10))
	holder.add_child(particles)
	return holder


func _point(p: Dictionary) -> Node3D:
	var mesh := SphereMesh.new()
	mesh.radius = float(p.get("radius_m", 2.0))
	mesh.height = mesh.radius * 2.0
	mesh.material = _glow_material(_color(p["rgba"]), 1.0)
	var mi := MeshInstance3D.new()
	mi.name = str(p.get("name", "point"))
	mi.mesh = mesh
	mi.position = _vec(p["enu"])
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return mi


func _glow_material(color: Color, alpha: float) -> StandardMaterial3D:
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.albedo_color = Color(color.r, color.g, color.b, alpha)
	if alpha < 1.0:
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.emission_enabled = true
	mat.emission = color
	mat.emission_energy_multiplier = 1.4
	return mat


func _jet_color(t: float, alpha: float = 1.0) -> Color:
	var tc := clampf(t, 0.0, 1.0)
	return Color(
		clampf(1.5 - absf(4.0 * tc - 3.0), 0.0, 1.0),
		clampf(1.5 - absf(4.0 * tc - 2.0), 0.0, 1.0),
		clampf(1.5 - absf(4.0 * tc - 1.0), 0.0, 1.0),
		alpha
	)


# ---------------------------------------------------------------------------------------------- TCP Socket I/O
func _send_event(payload: Dictionary) -> void:
	if args.has("port") and peer.get_status() == StreamPeerTCP.STATUS_CONNECTED:
		peer.put_data((JSON.stringify(payload) + "\n").to_utf8_buffer())


func _poll_socket() -> void:
	if not args.has("port"):
		return
	peer.poll()
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return
	var n := peer.get_available_bytes()
	if n <= 0:
		return
	inbox += peer.get_utf8_string(n)
	var cut := inbox.find("\n")
	while cut >= 0:
		var msg = JSON.parse_string(inbox.substr(0, cut))
		inbox = inbox.substr(cut + 1)
		if typeof(msg) == TYPE_DICTIONARY:
			var md: Dictionary = msg
			match str(md.get("type", "")):
				"ui":
					_apply_ui(md)
				"reload":
					_reload_scene(str(md.get("scene", "")), bool(md.get("keep_camera", true)))
				"maps_update":
					_apply_maps_update(md)
				"contour":
					_build_contour(md.get("contour"), bool(md.get("fly", true)))
				"water":
					_build_water(md.get("water", []))
				"camera":
					if not orbit and not street_on:
						apply_camera(md)
				"quit":
					get_tree().quit()
		cut = inbox.find("\n")


func tiles_loaded() -> int:
	var n := 0
	for ts in tilesets:
		n += (ts as Node).get_child_count()
	return n


func _maybe_shot() -> void:
	if Time.get_ticks_msec() - started_ms < int(float(args.get("shot-after", "25")) * 1000.0):
		return
	shot_taken = true
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	img.save_png(str(args["shot"]))
	print("SHARC shot saved: ", args["shot"], " tiles=", tiles_loaded())
	get_tree().quit()


func _forget_token() -> void:
	if FileAccess.file_exists(TOKEN_CACHE):
		DirAccess.remove_absolute(ProjectSettings.globalize_path(TOKEN_CACHE))


# ---------------------------------------------------------------------------------------------- Helpers
func _parse_args(list: PackedStringArray) -> Dictionary:
	var out := {}
	var i := 0
	while i < list.size():
		if list[i].begins_with("--") and i + 1 < list.size():
			out[list[i].substr(2)] = list[i + 1]
			i += 2
		else:
			i += 1
	return out


func _read_json(path: String) -> Dictionary:
	if path == "" or not FileAccess.file_exists(path):
		push_warning("SHARC: no scene file (%s)" % path)
		return {}
	var data = JSON.parse_string(FileAccess.get_file_as_string(path))
	return data if typeof(data) == TYPE_DICTIONARY else {}


func _vec(v: Variant) -> Vector3:
	var a: Array = v
	return Vector3(float(a[0]), float(a[1]), float(a[2]))


func _basis(cols: Variant) -> Basis:
	var a: Array = cols
	return Basis(_vec(a[0]), _vec(a[1]), _vec(a[2]))


func _color(c: Variant) -> Color:
	var a: Array = c
	return Color(float(a[0]), float(a[1]), float(a[2]), float(a[3]) if a.size() > 3 else 1.0)


func _basis_y_to(dir: Vector3) -> Basis:
	var d := dir.normalized() if dir.length_squared() > 1e-12 else Vector3(0, 1, 0)
	var helper := Vector3(0, 0, 1) if absf(d.z) < 0.9 else Vector3(1, 0, 0)
	var x := helper.cross(d).normalized()
	var z := x.cross(d).normalized()
	return Basis(x, d, z)


func _png_path(v: Variant) -> String:
	return str(v) if typeof(v) == TYPE_STRING else ""
