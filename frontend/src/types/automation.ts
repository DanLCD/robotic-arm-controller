export type AutomationMode = 'sorting' | 'arm_pick';
export type BottleColor = 'red' | 'blue' | 'yellow';
export type PoseColorFilter = 'all' | BottleColor;

export interface ArmPoseStep {
  id: string;
  name: string;
  angles: number[];
  color: PoseColorFilter;
  delay_after_s?: number;
}

export interface GateTimingConfig {
  travel_delay_s: number;
  hold_duration_s: number;
  closed_angle: number;
  open_angle: number;
}

export interface ArmPickPoses {
  pick_approach: number[];
  pick_grasp: number[];
  safe_lift: number[];
  drop_red: number[];
  drop_blue: number[];
  drop_yellow: number[];
}

export interface AutomationConfig {
  mode: AutomationMode;
  belt_speed_hz: number;
  belt_invert?: boolean;
  roi: number[];
  camera_flip_h?: boolean;
  camera_flip_v?: boolean;
  min_area_pct: number;
  confirm_frames: number;
  pick_align_delay_s: number;
  arm_speed_dps: number;
  grasp_angle: number;
  release_angle: number;
  gates: Record<BottleColor, GateTimingConfig>;
  arm_poses: ArmPickPoses;
  arm_home_pose?: number[];
  arm_sequence?: ArmPoseStep[];
  hsv_ranges?: Record<BottleColor, number[][][]>;
}

export interface AutomationState {
  running: boolean;
  mode: AutomationMode;
  phase: string;
  last_detected_color: BottleColor | null;
  counts: Record<BottleColor, number>;
  belt_running: boolean;
  belt_speed_hz: number;
  belt_direction: number;
  gates: Record<BottleColor, number>;
  config: AutomationConfig;
}
