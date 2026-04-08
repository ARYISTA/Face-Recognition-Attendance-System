import cv2
import numpy as np
import mysql.connector
from deepface import DeepFace
import mediapipe as mp
from datetime import datetime
from scipy.spatial.distance import cosine
import time
import collections

def connect_to_mysql():
    try:
        conn = mysql.connector.connect(
            host="localhost",
            user="root",
            password="Dhrumil332211",
            database="face_recognition"
        )
        cursor = conn.cursor(dictionary=True)
        print("[INFO] Connected to MySQL successfully.")
        return conn, cursor
    except mysql.connector.Error as err:
        print(f"[ERROR] MySQL connection failed: {err}")
        return None, None

def get_registered_faces(cursor):
    try:
        cursor.execute("SELECT name, enrollment_no, embedding FROM face_data")
        records = cursor.fetchall()
        
        stored_faces = []
        for record in records:
            embedding = np.array(list(map(float, record['embedding'].split(','))))
            stored_faces.append((record['name'], record['enrollment_no'], embedding))
            
        print(f"[INFO] Loaded {len(stored_faces)} registered faces.")
        return stored_faces
    except Exception as e:
        print(f"[ERROR] Failed to load registered faces: {e}")
        return []

# Initialize MediaPipe Face Detection
mp_face_detection = mp.solutions.face_detection
face_detection = mp_face_detection.FaceDetection(min_detection_confidence=0.5)
mp_drawing = mp.solutions.drawing_utils

# Detect faces using MediaPipe
def detect_faces_mp(frame):
    frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    results = face_detection.process(frame_rgb)
    faces = []
    
    if results.detections:
        ih, iw, _ = frame.shape
        for detection in results.detections:
            bboxC = detection.location_data.relative_bounding_box
            
            # Convert relative coordinates to absolute
            x = int(bboxC.xmin * iw)
            y = int(bboxC.ymin * ih)
            w = int(bboxC.width * iw)
            h = int(bboxC.height * ih)
            
            # Add some margin for better face recognition
            margin_x = int(w * 0.2)
            margin_y = int(h * 0.2)
            
            x = max(0, x - margin_x)
            y = max(0, y - margin_y)
            w = min(iw - x, w + 2 * margin_x)
            h = min(ih - y, h + 2 * margin_y)
            
            face_crop = frame[y:y+h, x:x+w]
            faces.append((face_crop, (x, y, w, h)))
            
    return faces

# Enhance face image quality
def enhance_face_image(face_img):
    if face_img is None or face_img.size == 0:
        return None
    
    # Apply CLAHE to improve contrast
    lab = cv2.cvtColor(face_img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    cl = clahe.apply(l)
    merged = cv2.merge((cl, a, b))
    enhanced = cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)
    
    # Apply slight blur to reduce noise
    enhanced = cv2.GaussianBlur(enhanced, (3, 3), 0)
    
    return enhanced

def recognize_face():
    conn, cursor = connect_to_mysql()
    if conn is None or cursor is None:
        return None

    stored_faces = get_registered_faces(cursor)
    if not stored_faces:
        cursor.close()
        conn.close()
        return []

    # For tracking face recognition over multiple frames
    face_recognition_counter = collections.defaultdict(int)
    required_detections = 3  # Require multiple detections before marking attendance
    max_consecutive_failures = 10
    recognized_students = []
    recognized_ids = set()
    
    # Use Facenet as default model
    model_name = "Facenet"
    
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("[ERROR] Camera not accessible.")
        cursor.close()
        conn.close()
        return None

    # Set camera properties for better quality
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
    cap.set(cv2.CAP_PROP_FPS, 15)  # Lower FPS for more stable frames

    print("[INFO] Starting recognition... Press 'q' to quit early.")
    start_time = time.time()
    timeout = 15  # Extended timeout for lower quality cameras
    frame_skip = 3  # Process every 3rd frame
    frame_count = 0
    consecutive_failures = 0

    while time.time() - start_time < timeout:
        ret, frame = cap.read()
        if not ret:
            consecutive_failures += 1
            if consecutive_failures > max_consecutive_failures:
                print("[ERROR] Too many consecutive frame failures.")
                break
            continue
        
        consecutive_failures = 0
        frame_count += 1
        if frame_count % frame_skip != 0:
            continue

        display_frame = frame.copy()
        faces = detect_faces_mp(frame)

        for face_crop, bbox in faces:
            if face_crop is None or face_crop.size == 0:
                continue
                
            try:
                # Enhance the face quality
                enhanced_face = enhance_face_image(face_crop)
                if enhanced_face is None:
                    continue
                    
                face_resized = cv2.resize(enhanced_face, (224, 224))
                
                try:
                    # Get face embedding
                    embedding = DeepFace.represent(face_resized, model_name=model_name, enforce_detection=False)[0]['embedding']
                    embedding = np.array(embedding)
                    embedding = embedding / np.linalg.norm(embedding)
                    
                    # Match against database
                    best_match = None
                    best_similarity = 0.65  # Threshold for matching
                    
                    for name, enrollment_no, db_embedding in stored_faces:
                        if enrollment_no in recognized_ids:  # Skip already recognized students
                            continue
                            
                        similarity = 1 - cosine(embedding, db_embedding)
                        
                        if similarity > best_similarity:
                            best_similarity = similarity
                            best_match = (name, enrollment_no, similarity)
                    
                    if best_match:
                        name, enrollment_no, similarity = best_match
                        
                        # Increment counter for this student
                        face_recognition_counter[enrollment_no] += 1
                        
                        # Only mark attendance after seeing face multiple times
                        if face_recognition_counter[enrollment_no] >= required_detections and enrollment_no not in recognized_ids:
                            recognized_ids.add(enrollment_no)
                            recognized_students.append((name, enrollment_no))
                            
                            # Log attendance
                            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                            
                            # Check if confidence column exists
                            try:
                                cursor.execute("""
                                    INSERT INTO attendance_records (enrollment_no, name, status, timestamp, recognition_method, confidence)
                                    VALUES (%s, %s, %s, %s, %s, %s)
                                """, (enrollment_no, name, "present", timestamp, "face_recognition", f"{similarity:.2f}"))
                            except:
                                # Fallback to version without confidence column
                                cursor.execute("""
                                    INSERT INTO attendance_records (enrollment_no, name, status, timestamp, recognition_method)
                                    VALUES (%s, %s, %s, %s, %s)
                                """, (enrollment_no, name, "present", timestamp, "face_recognition"))
                            
                            conn.commit()
                            print(f"[INFO] Recognized: {name} ({enrollment_no}) with confidence {similarity:.2f}")
                    
                    # Visual feedback for recognition
                    x, y, w, h = bbox
                    color = (0, 255, 0) if best_match else (0, 165, 255)
                    cv2.rectangle(display_frame, (x, y), (x + w, y + h), color, 2)
                    
                    if best_match:
                        name, enrollment_no, _ = best_match
                        count = face_recognition_counter[enrollment_no]
                        status = "Recognized!" if count >= required_detections else f"Confirming... {count}/{required_detections}"
                        cv2.putText(display_frame, f"{name}: {status}", (x, y - 10),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
                
                except Exception as e:
                    print(f"[WARNING] Face processing failed: {e}")
                    continue

            except Exception as e:
                print(f"[ERROR] General processing failed: {e}")
                continue

        # Display time remaining
        time_left = int(timeout - (time.time() - start_time))
        cv2.putText(display_frame, f"Time Left: {time_left}s | Recognized: {len(recognized_students)}", 
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 100, 0), 2)
        cv2.imshow("Face Recognition", display_frame)

        if cv2.waitKey(1) & 0xFF == ord('q'):
            break

    cap.release()
    cv2.destroyAllWindows()
    cursor.close()
    conn.close()
    return recognized_students

def mark_manual_attendance(student_data):
    conn, cursor = connect_to_mysql()
    if conn is None or cursor is None:
        return False

    try:
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for enrollment_no, name in student_data:
            cursor.execute("""
                INSERT INTO attendance_records (enrollment_no, name, status, timestamp, recognition_method)
                VALUES (%s, %s, %s, %s, %s)
            """, (enrollment_no, name, "present", timestamp, "manual"))
        conn.commit()
        print(f"[INFO] Manual attendance recorded for {len(student_data)} students.")
        return True
    except Exception as e:
        print(f"[ERROR] Failed to mark manual attendance: {e}")
        return False
    finally:
        cursor.close()
        conn.close()

if __name__ == "__main__":
    recognized = recognize_face()
    if recognized:
        print("\n=== Attendance Marked ===")
        for name, enrollment in recognized:
            print(f"✅ {name} ({enrollment})")
    else:
        print("[INFO] No student was recognized.")