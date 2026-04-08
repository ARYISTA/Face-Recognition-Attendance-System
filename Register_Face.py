import cv2
import os
import numpy as np
import pyttsx3
import mysql.connector
from deepface import DeepFace
import mediapipe as mp
import sys
import time

# Text-to-Speech Initialization
engine = pyttsx3.init()
engine.setProperty('rate', 160)
engine.setProperty('volume', 1.0)

# Create folder to save face images
face_dir = "captured_faces"
os.makedirs(face_dir, exist_ok=True)

# Use MediaPipe for more robust face detection
mp_face_detection = mp.solutions.face_detection
face_detection = mp_face_detection.FaceDetection(min_detection_confidence=0.5)
mp_drawing = mp.solutions.drawing_utils

# Get name and enrollment number from Flask args
if len(sys.argv) < 3:
    print("Usage: python register_face.py <name> <enrollment_no>")
    sys.exit(1)

name = sys.argv[1]
enrollment_no = sys.argv[2]

# Database connection
def connect_to_mysql():
    try:
        conn = mysql.connector.connect(
            host="localhost",
            user="root",
            password="Dhrumil332211",
            database="face_recognition"
        )
        cursor = conn.cursor()
        print("[INFO] Connected to MySQL database.")
        return conn, cursor
    except mysql.connector.Error as err:
        print(f"[ERROR] MySQL connection failed: {err}")
        return None, None

# Face Detection using MediaPipe
def detect_faces_mp(frame):
    # Convert to RGB for MediaPipe
    frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    results = face_detection.process(frame_rgb)
    
    if results.detections:
        detection = results.detections[0]  # Get the first face detection
        bboxC = detection.location_data.relative_bounding_box
        ih, iw, _ = frame.shape
        
        # Convert relative coordinates to absolute
        x = int(bboxC.xmin * iw)
        y = int(bboxC.ymin * ih)
        w = int(bboxC.width * iw)
        h = int(bboxC.height * ih)
        
        # Add slight margin
        margin_x = int(w * 0.1)
        margin_y = int(h * 0.1)
        
        x = max(0, x - margin_x)
        y = max(0, y - margin_y)
        w = min(iw - x, w + 2 * margin_x)
        h = min(ih - y, h + 2 * margin_y)
        
        return frame[y:y+h, x:x+w], (x, y, w, h)
    return None, None

# Enhance face quality with basic processing
def enhance_face_image(face_img):
    if face_img is None or face_img.size == 0:
        return None
    
    # Convert to grayscale and back for better contrast
    gray = cv2.cvtColor(face_img, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    equalized = clahe.apply(gray)
    enhanced = cv2.cvtColor(equalized, cv2.COLOR_GRAY2BGR)
    
    return enhanced

# Face Registration Process
def register_face():
    conn, cursor = connect_to_mysql()
    if not conn or not cursor:
        return

    # Default to Facenet model
    model_name = "Facenet"
    
    try:
        # Try to get a sample existing embedding to determine the model in use
        cursor.execute("SELECT embedding FROM face_data LIMIT 1")
        result = cursor.fetchone()
        
        if result:
            # Count dimensions in existing embedding
            sample_embedding = result[0].split(',')
            embedding_size = len(sample_embedding)
            
            # Verify if it's the Facenet model
            if embedding_size == 128:
                print("[INFO] Using Facenet model (128 dimensions) to match existing database")
            else:
                print(f"[INFO] Using Facenet model for new database with {embedding_size} dimensions")
        else:
            print("[INFO] No existing embeddings found, using Facenet model")
    except Exception as e:
        print(f"[WARNING] Could not determine existing model: {e}")

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("[ERROR] Camera not accessible.")
        return
    
    # Set lower resolution for faster processing
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    
    # Reduced number of poses for faster registration
    poses = ["Front", "Left", "Right", "Neutral"]
    images_per_pose = 2
    face_images = []

    for pose in poses:
        engine.say(f"Please move your face to the {pose} position.")
        engine.runAndWait()
        print(f"[INFO] Capturing for pose: {pose}")

        successful_captures = 0
        retries = 0
        
        while successful_captures < images_per_pose and retries < 30:
            ret, frame = cap.read()
            if not ret:
                continue

            face_crop, bbox = detect_faces_mp(frame)

            if face_crop is not None and face_crop.size != 0:
                enhanced_face = enhance_face_image(face_crop)
                
                if enhanced_face is not None:
                    # Size for Facenet
                    input_size = 160
                    face_resized = cv2.resize(enhanced_face, (input_size, input_size))
                    
                    try:
                        # Quick quality check
                        if face_resized.shape[0] >= 50 and face_resized.shape[1] >= 50:
                            face_images.append(face_resized)
                            
                            file_path = os.path.join(face_dir, f"{name}_{enrollment_no}_{pose}_{successful_captures+1}.jpg")
                            cv2.imwrite(file_path, face_resized)
                            print(f"[INFO] Captured image: {file_path}")
                            successful_captures += 1
                            
                            # Display success feedback
                            cv2.putText(frame, "Captured!", (10, 60),
                                      cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
                            time.sleep(0.3)
                    except Exception as e:
                        print(f"[WARNING] Face quality issue: {e}")

            retries += 1

            # Visual feedback
            frame_display = frame.copy()
            if bbox:
                x, y, w, h = bbox
                cv2.rectangle(frame_display, (x, y), (x+w, y+h), (0, 255, 0), 2)
                cv2.putText(frame_display, f"Pose: {pose} ({successful_captures}/{images_per_pose})",
                          (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
            cv2.imshow("Register Face", frame_display)

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'):
                break

    cap.release()
    cv2.destroyAllWindows()

    if not face_images:
        print("[ERROR] No faces captured.")
        return

    # Generate embeddings with Facenet model
    try:
        # Calculate average embedding from all captured faces
        all_embeddings = []
        
        print(f"[INFO] Generating face embeddings using {model_name} model...")
        
        for face_img in face_images:
            try:
                # Use Facenet model
                embedding = DeepFace.represent(face_img, model_name=model_name, enforce_detection=False)[0]['embedding']
                embedding = np.array(embedding)
                embedding = embedding / np.linalg.norm(embedding)  # Normalize
                all_embeddings.append(embedding)
            except Exception as e:
                print(f"[WARNING] Failed to get embedding: {e}")
                
        if all_embeddings:
            # Calculate average embedding
            avg_embedding = np.mean(all_embeddings, axis=0)
            avg_embedding = avg_embedding / np.linalg.norm(avg_embedding)
            
            # Store in database
            embedding_str = ",".join(map(str, avg_embedding))
            cursor.execute("""
                INSERT INTO face_data (name, enrollment_no, embedding) 
                VALUES (%s, %s, %s)
            """, (name, enrollment_no, embedding_str))
                
            conn.commit()
            print(f"[INFO] User {name} ({enrollment_no}) registered successfully with {model_name} model.")
            print(f"[INFO] Embedding dimensions: {len(avg_embedding)}")
        else:
            print("[ERROR] Failed to generate embeddings.")

    except Exception as e:
        print(f"[ERROR] Failed to generate/save embeddings: {e}")

    cursor.close()
    conn.close()

if __name__ == "__main__":
    register_face()